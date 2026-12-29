import io
import json
import re
import zipfile
from pathlib import Path
from typing import Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.services.sap_calculator import get_template, list_template_summaries

SAP_TEMPLATE_KEYS = {t["key"] for t in list_template_summaries()}
GRADE_PATTERN = re.compile(r"\b([A-F])\s*:\s*(\d+)\b")


def _format_sap_banner(title: str) -> str:
    """Ubah 'MODUL 1 - JURNAL' -> 'JURNAL MODUL 1', 'MODUL 2 - TAKE HOME' -> 'TAKE HOME MODUL 2'."""
    clean = (title or "").strip().upper()
    m = re.match(r"^MODUL\s+(\d+)\s*-\s*(.+)$", clean)
    if m:
        num, kind = m.group(1), m.group(2).strip()
        return f"{kind} MODUL {num}"
    return clean or "REKAP NILAI SAP"


def _parse_grade_counts(reason: str | None) -> dict[str, int]:
    counts = {k: 0 for k in ("A", "B", "C", "D", "E", "F")}
    if not reason:
        return counts
    for letter, num in GRADE_PATTERN.findall(reason):
        counts[letter] = int(num)
    return counts


def _extract_sap_user_id(sub) -> str:
    raw = getattr(sub, "ai_raw_json", None)
    if not raw:
        return "-"
    try:
        data = json.loads(raw)
        ids = data.get("detected_identities") or []
        if ids:
            return ", ".join(str(x) for x in ids if x)
    except Exception:
        pass
    return "-"


def _build_sap_gradebook_xlsx(assignment, submissions: Iterable) -> io.BytesIO:
    title = (assignment.title or "").strip()
    banner_title = _format_sap_banner(title)
    template_items = get_template(title)
    criteria = sorted(assignment.criteria, key=lambda x: x.order_index)

    # Styles
    thin = Side(border_style="thin", color="CBD5E1")
    med_dark = Side(border_style="medium", color="0F172A")
    border_cell = Border(left=thin, right=thin, top=thin, bottom=thin)

    fill_banner = PatternFill("solid", fgColor="CBD5E1")
    fill_id_bar = PatternFill("solid", fgColor="F1F5F9")
    fill_hdr = PatternFill("solid", fgColor="0F172A")
    fill_summary = PatternFill("solid", fgColor="E2E8F0")
    fill_final = PatternFill("solid", fgColor="DBEAFE")
    fill_warn = PatternFill("solid", fgColor="FEE2E2")
    fill_alt = PatternFill("solid", fgColor="F8FAFC")
    fill_white = PatternFill("solid", fgColor="FFFFFF")

    font_banner = Font(name="Calibri", size=13, bold=True, color="0F172A")
    font_hdr = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    font_id = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_body = Font(name="Calibri", size=10, color="0F172A")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_warn = Font(name="Calibri", size=10, bold=True, color="991B1B")
    font_final = Font(name="Calibri", size=11, bold=True, color="0F172A")

    align_c = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_l = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_r = Alignment(horizontal="right", vertical="center")

    wb = Workbook()

    # ============================================================
    # SHEET 1: Rekap Ringkas (1 baris per mahasiswa)
    # ============================================================
    ws1 = wb.active
    ws1.title = "Rekap Ringkas"
    ws1.views.sheetView[0].showGridLines = True

    ws1.merge_cells("A1:J1")
    ws1["A1"] = f"REKAP NILAI — {banner_title}"
    ws1["A1"].font = font_banner
    ws1["A1"].fill = fill_banner
    ws1["A1"].alignment = align_c
    ws1.row_dimensions[1].height = 28

    headers_s1 = [
        "NIM",
        "Nama Mahasiswa",
        "Kelas",
        "User ID SAP",
        "Nama File",
        "Status",
        "Total Skor Mentah",
        "Penalti",
        "Nilai Akhir",
        "Catatan Penalti / Roster",
    ]
    ws1.row_dimensions[2].height = 24
    for col_idx, h in enumerate(headers_s1, start=1):
        cell = ws1.cell(row=2, column=col_idx, value=h)
        cell.font = font_hdr
        cell.fill = fill_hdr
        cell.alignment = align_c
        cell.border = border_cell

    ws1.freeze_panes = "A3"

    # ============================================================
    # SHEET 2: Rekap Detail (blok per mahasiswa sesuai template SE)
    # ============================================================
    ws2 = wb.create_sheet("Rekap Detail")
    ws2.views.sheetView[0].showGridLines = True

    headers_s2 = [
        "Unit",
        "Exercise",
        "Task",
        "Poin",
        "Jumlah SS",
        "Nilai Maksimal",
        "Nilai / SS",
        "A (1 Poin)",
        "B (0,75 Poin)",
        "C (0,5 Poin)",
        "D (0,5 Poin)",
        "E (0,25 Poin)",
        "F (0 Poin)",
        "Nilai Mahasiswa",
    ]

    cur_row = 1
    summary_refs: list[tuple[str, str, str, str, str]] = []

    for sub in submissions:
        score_map = {s.criterion_id: s for s in (sub.scores or [])}
        sap_user = _extract_sap_user_id(sub)
        note_text = (getattr(sub, "auto_penalty_note", None) or "").strip() or "-"
        penalty_val = float(getattr(sub, "auto_penalty_score", 0.0) or 0.0)
        is_plag_warn = "PLAGIARISME" in note_text.upper()

        # Baris Banner Judul Dinamis
        ws2.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=14)
        banner = ws2.cell(row=cur_row, column=1, value=banner_title)
        banner.font = font_banner
        banner.fill = fill_banner
        banner.alignment = align_c
        ws2.row_dimensions[cur_row].height = 26
        for c in range(1, 15):
            ws2.cell(row=cur_row, column=c).border = Border(
                top=med_dark,
                bottom=thin,
                left=thin if c == 1 else None,
                right=thin if c == 14 else None,
            )
        cur_row += 1

        # Baris Identitas Mahasiswa
        ws2.merge_cells(start_row=cur_row, start_column=1, end_row=cur_row, end_column=3)
        ws2.cell(row=cur_row, column=1, value=f"NIM: {sub.nim or '-'}")
        ws2.merge_cells(start_row=cur_row, start_column=4, end_row=cur_row, end_column=7)
        ws2.cell(row=cur_row, column=4, value=f"Nama: {sub.student_name or '-'}")
        ws2.merge_cells(start_row=cur_row, start_column=8, end_row=cur_row, end_column=9)
        ws2.cell(row=cur_row, column=8, value=f"Kelas: {sub.class_name or '-'}")
        ws2.merge_cells(start_row=cur_row, start_column=10, end_row=cur_row, end_column=11)
        ws2.cell(row=cur_row, column=10, value=f"User ID: {sap_user}")
        ws2.merge_cells(start_row=cur_row, start_column=12, end_row=cur_row, end_column=14)
        ws2.cell(row=cur_row, column=12, value=f"Status: {sub.status or '-'}")
        ws2.row_dimensions[cur_row].height = 21
        for c in range(1, 15):
            cell = ws2.cell(row=cur_row, column=c)
            cell.font = font_id
            cell.fill = fill_id_bar
            cell.alignment = align_l if c in (1, 4) else align_c
            cell.border = border_cell
        cur_row += 1

        # Baris Header Tabel
        ws2.row_dimensions[cur_row].height = 24
        for col_idx, h in enumerate(headers_s2, start=1):
            cell = ws2.cell(row=cur_row, column=col_idx, value=h)
            cell.font = font_hdr
            cell.fill = fill_hdr
            cell.alignment = align_c
            cell.border = border_cell
        cur_row += 1

        # Baris Item Penilaian
        first_item_row = cur_row
        for idx, crit in enumerate(criteria):
            tpl = template_items[idx] if idx < len(template_items) else None
            sc = score_map.get(crit.id)
            reason = getattr(sc, "ai_reason", None) if sc else None
            counts = _parse_grade_counts(reason)

            unit = tpl["unit"] if tpl else "-"
            exercise = tpl["exercise"] if tpl else crit.name
            task = tpl["task"] if tpl else "-"
            poin = tpl["poin"] if tpl else "-"
            jumlah_ss = int(tpl["jumlah_ss"]) if tpl else 0
            nilai_maks = float(tpl["nilai_maks"]) if tpl else float(crit.max_score or 0.0)
            is_feedback = bool(tpl.get("is_feedback")) if tpl else False

            r = cur_row
            per_ss_formula = f"=IF(E{r}>0,ROUND(F{r}/E{r},2),0)" if (not is_feedback and jumlah_ss > 0) else "-"
            row_vals = [
                unit,
                exercise,
                task,
                poin,
                jumlah_ss,
                nilai_maks,
                per_ss_formula,
                counts["A"],
                counts["B"],
                counts["C"],
                counts["D"],
                counts["E"],
                counts["F"],
            ]
            ws2.row_dimensions[cur_row].height = 19
            row_fill = fill_alt if idx % 2 == 1 else fill_white
            for col_idx, val in enumerate(row_vals, start=1):
                cell = ws2.cell(row=cur_row, column=col_idx, value=val)
                cell.font = font_body
                cell.fill = row_fill
                cell.alignment = align_c
                cell.border = border_cell
                if col_idx in (6, 7) and isinstance(val, (int, float)) or (col_idx == 7 and str(val).startswith("=")):
                    cell.number_format = "0.00"

            # Gunakan formula Excel otomatis bila item berbasis A-F dan skornya cocok dengan hitungan A-F;
            # untuk Feedback atau skor hasil edit manual tanpa mengubah A-F, tulis angka final_score langsung.
            final_item_score = (
                float(sc.final_score)
                if sc and sc.final_score is not None
                else (float(sc.ai_score) if sc and sc.ai_score is not None else 0.0)
            )
            counts_sum = sum(counts.values())
            expected_from_counts = (
                min(
                    nilai_maks,
                    (
                        (
                            counts["A"] * 1.0
                            + counts["B"] * 0.75
                            + counts["C"] * 0.5
                            + counts["D"] * 0.5
                            + counts["E"] * 0.25
                        )
                        / jumlah_ss
                    )
                    * nilai_maks,
                )
                if jumlah_ss > 0
                else 0.0
            )
            counts_match = abs(round(expected_from_counts, 2) - round(final_item_score, 2)) <= 0.01

            if not is_feedback and jumlah_ss > 0 and counts_sum > 0 and counts_match:
                score_val_or_formula = (
                    f"=IF(E{r}>0,ROUND(((H{r}*1+I{r}*0.75+J{r}*0.5+K{r}*0.5+L{r}*0.25+M{r}*0)/E{r})*F{r},2),0)"
                )
            else:
                score_val_or_formula = round(final_item_score, 2)

            score_cell = ws2.cell(row=r, column=14, value=score_val_or_formula)
            score_cell.font = font_bold
            score_cell.fill = row_fill
            score_cell.alignment = align_r
            score_cell.number_format = "0.00"
            score_cell.border = border_cell
            cur_row += 1

        last_item_row = max(first_item_row, cur_row - 1)

        # Ringkasan 1: Total Skor Mentah
        raw_row = cur_row
        ws2.merge_cells(start_row=raw_row, start_column=1, end_row=raw_row, end_column=13)
        lbl = ws2.cell(row=raw_row, column=1, value="Total Skor Mentah")
        lbl.font = font_bold
        lbl.alignment = align_r
        raw_val = ws2.cell(row=raw_row, column=14, value=f"=SUM(N{first_item_row}:N{last_item_row})")
        raw_val.font = font_bold
        raw_val.alignment = align_r
        raw_val.number_format = "0.00"
        for c in range(1, 15):
            cell = ws2.cell(row=raw_row, column=c)
            cell.fill = fill_summary
            cell.border = border_cell
        ws2.row_dimensions[raw_row].height = 20
        cur_row += 1

        # Ringkasan 2: Penalti + Catatan
        pen_row = cur_row
        ws2.merge_cells(start_row=pen_row, start_column=1, end_row=pen_row, end_column=9)
        note_lbl = ws2.cell(row=pen_row, column=1, value=f"Catatan: {note_text}")
        note_lbl.font = font_warn if is_plag_warn else font_body
        note_lbl.alignment = align_l
        ws2.merge_cells(start_row=pen_row, start_column=10, end_row=pen_row, end_column=13)
        pen_lbl = ws2.cell(row=pen_row, column=10, value="Penalti")
        pen_lbl.font = font_bold
        pen_lbl.alignment = align_r
        pen_cell = ws2.cell(row=pen_row, column=14, value=-round(penalty_val, 2) if penalty_val else 0.0)
        pen_cell.font = font_bold
        pen_cell.alignment = align_r
        pen_cell.number_format = "0.00"
        for c in range(1, 15):
            cell = ws2.cell(row=pen_row, column=c)
            cell.fill = fill_warn if is_plag_warn else fill_summary
            cell.border = border_cell
        ws2.row_dimensions[pen_row].height = 20
        cur_row += 1

        # Ringkasan 3: Nilai Akhir
        fin_row = cur_row
        ws2.merge_cells(start_row=fin_row, start_column=1, end_row=fin_row, end_column=13)
        fin_lbl = ws2.cell(row=fin_row, column=1, value="Nilai Akhir")
        fin_lbl.font = font_final
        fin_lbl.alignment = align_r
        fin_cell = ws2.cell(row=fin_row, column=14, value=f"=MAX(0,ROUND(N{raw_row}+N{pen_row},2))")
        fin_cell.font = font_final
        fin_cell.alignment = align_r
        fin_cell.number_format = "0.00"
        for c in range(1, 15):
            cell = ws2.cell(row=fin_row, column=c)
            cell.fill = fill_final
            cell.border = Border(left=thin, right=thin, top=thin, bottom=med_dark)
        ws2.row_dimensions[fin_row].height = 22

        summary_refs.append((
            f"'Rekap Detail'!N{raw_row}",
            f"'Rekap Detail'!N{pen_row}",
            f"'Rekap Detail'!N{fin_row}",
            sap_user,
            note_text,
        ))

        # 2 baris kosong pemisah antar mahasiswa
        cur_row += 3

    # Isi Sheet 1 (Rekap Ringkas) dengan referensi ke total di Sheet 2
    for idx, sub in enumerate(submissions):
        r = idx + 3
        raw_ref, pen_ref, fin_ref, sap_user, note_text = summary_refs[idx]
        is_plag_warn = "PLAGIARISME" in note_text.upper()
        vals = [
            sub.nim or "-",
            sub.student_name or "-",
            sub.class_name or "-",
            sap_user,
            sub.original_filename or "-",
            sub.status or "-",
            f"={raw_ref}",
            f"={pen_ref}",
            f"={fin_ref}",
            note_text,
        ]
        ws1.row_dimensions[r].height = 20
        row_fill = fill_warn if is_plag_warn else (fill_alt if idx % 2 == 1 else fill_white)
        for col_idx, val in enumerate(vals, start=1):
            cell = ws1.cell(row=r, column=col_idx, value=val)
            cell.font = (
                font_bold if col_idx == 9
                else (font_warn if col_idx == 10 and is_plag_warn else font_body)
            )
            cell.fill = row_fill
            cell.border = border_cell
            if col_idx in (1, 3, 4, 6):
                cell.alignment = align_c
            elif col_idx in (7, 8, 9):
                cell.alignment = align_r
                cell.number_format = "0.00"
            else:
                cell.alignment = align_l

    widths_s1 = [16, 24, 8, 15, 44, 12, 18, 12, 14, 52]
    for col_idx, w in enumerate(widths_s1, start=1):
        ws1.column_dimensions[get_column_letter(col_idx)].width = w

    widths_s2 = [7, 10, 7, 7, 11, 14, 11, 11, 13, 12, 12, 13, 11, 16]
    for col_idx, w in enumerate(widths_s2, start=1):
        ws2.column_dimensions[get_column_letter(col_idx)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _build_standard_gradebook_xlsx(assignment, submissions: Iterable) -> io.BytesIO:
    """Format rekap standar (1 baris per mahasiswa) untuk mata kuliah non-SAP (mis. Alpro C#)."""
    criteria = sorted(assignment.criteria, key=lambda x: x.order_index)
    wb = Workbook()
    ws = wb.active
    ws.title = "Rekap Nilai"

    headers = ["NIM", "Nama", "Kelas", "Nama File", "Status"]
    headers += [c.name for c in criteria]
    headers += ["Penalti Auto", "Nilai Akhir", "Catatan Penalti"]

    fill_hdr = PatternFill("solid", fgColor="0F172A")
    font_hdr = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = fill_hdr
        cell.font = font_hdr
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for sub in submissions:
        score_map = {s.criterion_id: s for s in (sub.scores or [])}
        row = [
            sub.nim or "",
            sub.student_name or "",
            sub.class_name or "",
            sub.original_filename or "",
            sub.status or "",
        ]
        for c in criteria:
            sc = score_map.get(c.id)
            val = sc.final_score if sc and sc.final_score is not None else (sc.ai_score if sc else "")
            row.append(val)
        row.extend([
            sub.auto_penalty_score or 0.0,
            sub.final_score if sub.final_score is not None else "",
            sub.auto_penalty_note or "",
        ])
        ws.append(row)

    for col_idx in range(1, len(headers) + 1):
        ws.column_dimensions[get_column_letter(col_idx)].width = max(12, min(40, len(headers[col_idx - 1]) + 4))

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_gradebook_xlsx(assignment, submissions: Iterable) -> io.BytesIO:
    """Bangun file Excel rekap nilai.

    - Modul SAP (judul cocok dengan key di sap_templates.json): 2 sheet
      (`Rekap Ringkas` + `Rekap Detail` blok per mahasiswa sesuai template SE).
    - Mata kuliah lain (Alpro C#, dll.): format datar standar 1 sheet `Rekap Nilai`.
    """
    title = (assignment.title or "").strip()
    if title in SAP_TEMPLATE_KEYS:
        return _build_sap_gradebook_xlsx(assignment, submissions)
    return _build_standard_gradebook_xlsx(assignment, submissions)


def _safe_filename_part(text: str, fallback: str = "praktikan") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", (text or "").strip()).strip("_")
    return cleaned[:60] or fallback


def _merge_vertical_runs(ws, col_idx: int, rows_meta: list[tuple[int, str, str, str]]):
    """Merge vertikal sel berurutan yang identik (hierarkis: Unit -> Exercise -> Task)."""
    if not rows_meta:
        return

    def key_for(item):
        _, u, ex, tk = item
        if col_idx == 2:
            return (u,)
        if col_idx == 3:
            return (u, ex)
        return (u, ex, tk)

    start_idx = 0
    while start_idx < len(rows_meta):
        val_key = key_for(rows_meta[start_idx])
        if not val_key[-1] or val_key[-1] == "-":
            start_idx += 1
            continue
        end_idx = start_idx
        while end_idx + 1 < len(rows_meta) and key_for(rows_meta[end_idx + 1]) == val_key:
            end_idx += 1
        if end_idx > start_idx:
            ws.merge_cells(
                start_row=rows_meta[start_idx][0],
                start_column=col_idx,
                end_row=rows_meta[end_idx][0],
                end_column=col_idx,
            )
        start_idx = end_idx + 1


def _write_generator_section(
    ws,
    start_row: int,
    section_title: str,
    template_key: str,
    assignment_obj,
    submission_obj,
) -> int:
    """Tulis 1 tabel JURNAL atau TAKE HOME persis gaya GENERATOR NILAI SE (kolom B..T, 2 kolom per A-F)."""
    template_items = get_template(template_key)

    thin = Side(border_style="thin", color="64748B")
    med_dark = Side(border_style="medium", color="0F172A")
    border_cell = Border(left=thin, right=thin, top=thin, bottom=thin)

    fill_banner = PatternFill("solid", fgColor="BFBFBF")
    fill_hdr = PatternFill("solid", fgColor="D9F2D0")
    fill_total = PatternFill("solid", fgColor="E2E8F0")
    fill_final = PatternFill("solid", fgColor="DBEAFE")
    fill_warn = PatternFill("solid", fgColor="FEE2E2")
    fill_white = PatternFill("solid", fgColor="FFFFFF")
    fill_subval = PatternFill("solid", fgColor="F8FAFC")

    font_banner = Font(name="Calibri", size=13, bold=True, color="0F172A")
    font_hdr = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_body = Font(name="Calibri", size=10, color="0F172A")
    font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_warn = Font(name="Calibri", size=10, bold=True, color="991B1B")
    font_final = Font(name="Calibri", size=11, bold=True, color="0F172A")

    align_c = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_l = Alignment(horizontal="left", vertical="center", wrap_text=True)
    align_r = Alignment(horizontal="right", vertical="center")

    cur_row = start_row

    # 1. Banner judul (B..T)
    ws.merge_cells(start_row=cur_row, start_column=2, end_row=cur_row, end_column=20)
    bcell = ws.cell(row=cur_row, column=2, value=section_title)
    bcell.font = font_banner
    bcell.fill = fill_banner
    bcell.alignment = align_c
    ws.row_dimensions[cur_row].height = 26
    for c in range(2, 21):
        ws.cell(row=cur_row, column=c).border = Border(
            top=med_dark,
            bottom=thin,
            left=thin if c == 2 else None,
            right=thin if c == 20 else None,
        )
    cur_row += 1

    # 2. Header kolom (B..T, persis GENERATOR NILAI SE)
    ws.row_dimensions[cur_row].height = 24
    fixed_headers = [
        (2, "Unit"),
        (3, "Exercise"),
        (4, "Task"),
        (5, "Poin"),
        (6, "Jumlah SS"),
        (7, "Nilai Maksimal"),
    ]
    for c_idx, label in fixed_headers:
        cell = ws.cell(row=cur_row, column=c_idx, value=label)
        cell.font = font_hdr
        cell.fill = fill_hdr
        cell.alignment = align_c
        cell.border = border_cell

    grade_headers = [
        (8, 9, "A (1 Poin)"),
        (10, 11, "B (0,75 Poin)"),
        (12, 13, "C (0,5 Poin)"),
        (14, 15, "D (0,5 Poin)"),
        (16, 17, "E (0,25 Poin)"),
        (18, 19, "F (0 Poin)"),
    ]
    for c_start, c_end, label in grade_headers:
        ws.merge_cells(start_row=cur_row, start_column=c_start, end_row=cur_row, end_column=c_end)
        for c_idx in (c_start, c_end):
            cell = ws.cell(row=cur_row, column=c_idx)
            if c_idx == c_start:
                cell.value = label
            cell.font = font_hdr
            cell.fill = fill_hdr
            cell.alignment = align_c
            cell.border = border_cell

    t_hdr = ws.cell(row=cur_row, column=20, value="Nilai Mahasiswa")
    t_hdr.font = font_hdr
    t_hdr.fill = fill_hdr
    t_hdr.alignment = align_c
    t_hdr.border = border_cell
    cur_row += 1

    # Siapkan map skor submission jika sudah ada
    score_by_idx: dict[int, object] = {}
    if assignment_obj is not None and submission_obj is not None:
        sorted_crit = sorted(assignment_obj.criteria or [], key=lambda x: x.order_index)
        sc_map = {s.criterion_id: s for s in (submission_obj.scores or [])}
        for idx, crit in enumerate(sorted_crit):
            if crit.id in sc_map:
                score_by_idx[idx] = sc_map[crit.id]

    first_item_row = cur_row
    merge_meta: list[tuple[int, str, str, str]] = []

    for idx, tpl in enumerate(template_items):
        r = cur_row
        ws.row_dimensions[r].height = 20
        is_feedback = bool(tpl.get("is_feedback"))
        jumlah_ss = int(tpl.get("jumlah_ss") or 0)
        nilai_maks = float(tpl.get("nilai_maks") or 0.0)
        sc = score_by_idx.get(idx)

        if is_feedback:
            # Baris FEEDBACK (persis template: C:F merged 'FEEDBACK', G=nilai_maks, H:S kosong merged, T=nilai)
            fb_score = 0.0
            if sc is not None:
                fb_score = float(sc.final_score if sc.final_score is not None else (sc.ai_score or 0.0))

            ws.cell(row=r, column=2, value="").fill = fill_white
            ws.cell(row=r, column=2).border = border_cell

            ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=6)
            for c_idx in range(3, 7):
                cell = ws.cell(row=r, column=c_idx)
                if c_idx == 3:
                    cell.value = "FEEDBACK"
                cell.font = font_bold
                cell.fill = fill_white
                cell.alignment = align_c
                cell.border = border_cell

            g_cell = ws.cell(row=r, column=7, value=nilai_maks)
            g_cell.font = font_body
            g_cell.fill = fill_white
            g_cell.alignment = align_c
            g_cell.number_format = "0.00"
            g_cell.border = border_cell

            ws.merge_cells(start_row=r, start_column=8, end_row=r, end_column=19)
            for c_idx in range(8, 20):
                cell = ws.cell(row=r, column=c_idx)
                cell.fill = fill_subval
                cell.border = border_cell

            t_cell = ws.cell(row=r, column=20, value=round(fb_score, 2))
            t_cell.font = font_bold
            t_cell.fill = fill_white
            t_cell.alignment = align_r
            t_cell.number_format = "0.00"
            t_cell.border = border_cell

            cur_row += 1
            continue

        # Baris item SS normal
        unit_str = str(tpl.get("unit") or "-")
        ex_str = str(tpl.get("exercise") or "-")
        task_str = str(tpl.get("task") or "-")
        poin_str = str(tpl.get("poin") or "-")
        merge_meta.append((r, unit_str, ex_str, task_str))

        reason = getattr(sc, "ai_reason", None) if sc is not None else None
        counts = _parse_grade_counts(reason)

        base_vals = [
            (2, unit_str),
            (3, ex_str),
            (4, task_str),
            (5, poin_str),
            (6, jumlah_ss),
            (7, nilai_maks),
        ]
        for c_idx, val in base_vals:
            cell = ws.cell(row=r, column=c_idx, value=val)
            cell.font = font_body
            cell.fill = fill_white
            cell.alignment = align_c
            cell.border = border_cell
            if c_idx == 7:
                cell.number_format = "0.00"

        # 2 kolom per huruf: (count_col, formula_col)
        grade_cols = [
            ("A", 8, 9, "1"),
            ("B", 10, 11, "0.75"),
            ("C", 12, 13, "0.5"),
            ("D", 14, 15, "0.5"),
            ("E", 16, 17, "0.25"),
            ("F", 18, 19, "0"),
        ]
        for letter, cnt_col, val_col, weight_str in grade_cols:
            cnt_letter = get_column_letter(cnt_col)
            c_cnt = ws.cell(row=r, column=cnt_col, value=counts[letter] if submission_obj is not None else 0)
            c_cnt.font = font_body
            c_cnt.fill = fill_white
            c_cnt.alignment = align_c
            c_cnt.border = border_cell

            c_val = ws.cell(
                row=r,
                column=val_col,
                value=f"=IF(F{r}>0,(G{r}/F{r})*{weight_str}*{cnt_letter}{r},0)",
            )
            c_val.font = font_body
            c_val.fill = fill_subval
            c_val.alignment = align_r
            c_val.number_format = "0.00"
            c_val.border = border_cell

        # Kolom T: Nilai Mahasiswa
        if submission_obj is not None and sc is not None:
            final_item_score = float(sc.final_score if sc.final_score is not None else (sc.ai_score or 0.0))
            counts_sum = sum(counts.values())
            expected_from_counts = (
                min(
                    nilai_maks,
                    (
                        (
                            counts["A"] * 1.0
                            + counts["B"] * 0.75
                            + counts["C"] * 0.5
                            + counts["D"] * 0.5
                            + counts["E"] * 0.25
                        )
                        / jumlah_ss
                    )
                    * nilai_maks,
                )
                if jumlah_ss > 0
                else 0.0
            )
            counts_match = abs(round(expected_from_counts, 2) - round(final_item_score, 2)) <= 0.01
            if jumlah_ss > 0 and (counts_sum > 0 or final_item_score == 0.0) and counts_match:
                t_val = f"=MIN(SUM(I{r},K{r},M{r},O{r},Q{r},S{r}),G{r})"
            else:
                t_val = round(final_item_score, 2)
        else:
            t_val = f"=MIN(SUM(I{r},K{r},M{r},O{r},Q{r},S{r}),G{r})"

        t_cell = ws.cell(row=r, column=20, value=t_val)
        t_cell.font = font_bold
        t_cell.fill = fill_white
        t_cell.alignment = align_r
        t_cell.number_format = "0.00"
        t_cell.border = border_cell

        cur_row += 1

    last_item_row = max(first_item_row, cur_row - 1)

    # Merge vertikal kolom Unit, Exercise, Task persis GENERATOR NILAI SE
    _merge_vertical_runs(ws, 2, merge_meta)
    _merge_vertical_runs(ws, 3, merge_meta)
    _merge_vertical_runs(ws, 4, merge_meta)

    # 3. Baris TOTAL NILAI ... (persis GENERATOR NILAI SE)
    tot_row = cur_row
    ws.row_dimensions[tot_row].height = 22
    ws.merge_cells(start_row=tot_row, start_column=2, end_row=tot_row, end_column=6)
    ws.cell(row=tot_row, column=2, value=f"TOTAL NILAI {section_title}")
    ws.cell(row=tot_row, column=7, value=f"=SUM(G{first_item_row}:G{last_item_row})")
    ws.merge_cells(start_row=tot_row, start_column=8, end_row=tot_row, end_column=19)
    ws.cell(row=tot_row, column=8, value="TOTAL NILAI MAHASISWA")
    ws.cell(row=tot_row, column=20, value=f"=ROUND(SUM(T{first_item_row}:T{last_item_row}),2)")
    for c in range(2, 21):
        cell = ws.cell(row=tot_row, column=c)
        cell.font = font_bold
        cell.fill = fill_total
        cell.border = border_cell
        cell.alignment = align_r if c in (7, 20) else align_c
        if c in (7, 20):
            cell.number_format = "0.00"
    cur_row += 1

    # 4. Baris PENALTI + Catatan / Status
    pen_row = cur_row
    ws.row_dimensions[pen_row].height = 20
    if submission_obj is None:
        note_text = "Status: Belum ada submission"
        penalty_val = 0.0
    else:
        raw_note = (getattr(submission_obj, "auto_penalty_note", None) or "").strip()
        status_str = getattr(submission_obj, "status", None) or "-"
        note_text = f"Status: {status_str}" + (f" · {raw_note}" if raw_note else "")
        penalty_val = float(getattr(submission_obj, "auto_penalty_score", 0.0) or 0.0)
    is_plag = "PLAGIARISME" in note_text.upper()

    ws.merge_cells(start_row=pen_row, start_column=2, end_row=pen_row, end_column=13)
    ws.cell(row=pen_row, column=2, value=note_text)
    ws.merge_cells(start_row=pen_row, start_column=14, end_row=pen_row, end_column=19)
    ws.cell(row=pen_row, column=14, value="PENALTI")
    ws.cell(row=pen_row, column=20, value=-round(penalty_val, 2) if penalty_val else 0.0)
    for c in range(2, 21):
        cell = ws.cell(row=pen_row, column=c)
        cell.fill = fill_warn if is_plag else fill_total
        cell.border = border_cell
        if c == 2:
            cell.font = font_warn if is_plag else font_body
            cell.alignment = align_l
        elif c == 20:
            cell.font = font_bold
            cell.alignment = align_r
            cell.number_format = "0.00"
        else:
            cell.font = font_bold
            cell.alignment = align_r
    cur_row += 1

    # 5. Baris NILAI AKHIR
    fin_row = cur_row
    ws.row_dimensions[fin_row].height = 23
    ws.merge_cells(start_row=fin_row, start_column=2, end_row=fin_row, end_column=19)
    ws.cell(row=fin_row, column=2, value=f"NILAI AKHIR {section_title}")
    ws.cell(row=fin_row, column=20, value=f"=MAX(0,ROUND(T{tot_row}+T{pen_row},2))")
    for c in range(2, 21):
        cell = ws.cell(row=fin_row, column=c)
        cell.font = font_final
        cell.fill = fill_final
        cell.alignment = align_r
        cell.border = Border(left=thin, right=thin, top=thin, bottom=med_dark)
        if c == 20:
            cell.number_format = "0.00"
    cur_row += 1

    return cur_row


GENERATOR_TEMPLATE_PATH = Path(__file__).resolve().parent.parent / "data" / "generator_nilai_se_template.xlsx"

# Pemetaan persis baris item pada file GENERATOR NILAI SE - 2026.xlsx:
# (sheet_name, template_key, start_row, end_row, total_row, note_row)
_GENERATOR_SECTIONS = [
    ("MODUL 1", "MODUL 1 - JURNAL", 4, 15, 16, 19),
    ("MODUL 1", "MODUL 1 - TAKE HOME", 24, 37, 38, 41),
    ("MODUL 2", "MODUL 2 - JURNAL", 4, 10, 11, 14),
    ("MODUL 2", "MODUL 2 - TAKE HOME", 18, 30, 31, 34),
    ("MODUL 3", "MODUL 3 - JURNAL", 4, 13, 14, 17),
    ("MODUL 3", "MODUL 3 - TAKE HOME", 20, 24, 25, 28),
    ("MODUL 4", "MODUL 4 - JURNAL", 4, 16, 17, 20),
    ("MODUL 4", "MODUL 4 - TAKE HOME", 25, 30, 31, 34),
]

_GRADE_COL_SPEC = [
    ("A", 8, 9, "1"),
    ("B", 10, 11, "0.75"),
    ("C", 12, 13, "0.5"),
    ("D", 14, 15, "0.5"),
    ("E", 16, 17, "0.25"),
    ("F", 18, 19, "0"),
]


def _build_sap_student_from_official_template(
    student_info: dict,
    assignments_by_key: dict,
    submissions_by_key: dict,
) -> io.BytesIO:
    """Isi langsung file template resmi GENERATOR NILAI SE agar 100% identik warna, font, merge, dan layoutnya."""
    wb = load_workbook(GENERATOR_TEMPLATE_PATH)

    # Sisakan hanya 4 sheet: MODUL 1..MODUL 4
    for extra in list(wb.sheetnames):
        if extra not in ("MODUL 1", "MODUL 2", "MODUL 3", "MODUL 4"):
            del wb[extra]

    nim = student_info.get("nim") or "-"
    nama = student_info.get("nama") or "-"
    kelas = student_info.get("kelas") or "-"
    sap_user = student_info.get("sap_user") or "-"

    font_id = Font(name="Calibri", size=10, bold=True, color="0F172A")
    font_note = Font(name="Calibri", size=9.5, italic=True, color="334155")
    font_warn = Font(name="Calibri", size=9.5, bold=True, color="991B1B")
    align_l = Alignment(horizontal="left", vertical="center")
    align_r = Alignment(horizontal="right", vertical="center")

    # Tulis identitas mahasiswa di baris 1 tiap sheet (baris 1 memang kosong di template asli)
    for sheet_name in ("MODUL 1", "MODUL 2", "MODUL 3", "MODUL 4"):
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        ws.row_dimensions[1].height = 20
        ws["B1"] = f"NIM: {nim}   |   Nama: {nama}   |   Kelas: {kelas}   |   User ID SAP: {sap_user}"
        ws["B1"].font = font_id
        ws["B1"].alignment = align_l

    for sheet_name, template_key, start_row, end_row, total_row, note_row in _GENERATOR_SECTIONS:
        if sheet_name not in wb.sheetnames:
            continue
        ws = wb[sheet_name]
        template_items = get_template(template_key)
        asg = assignments_by_key.get(template_key)
        sub = submissions_by_key.get(template_key)

        score_by_idx: dict[int, object] = {}
        if asg is not None and sub is not None:
            sorted_crit = sorted(asg.criteria or [], key=lambda x: x.order_index)
            sc_map = {s.criterion_id: s for s in (sub.scores or [])}
            for idx, crit in enumerate(sorted_crit):
                if crit.id in sc_map:
                    score_by_idx[idx] = sc_map[crit.id]

        for idx, tpl in enumerate(template_items):
            r = start_row + idx
            if r > end_row:
                break
            sc = score_by_idx.get(idx)
            is_feedback = bool(tpl.get("is_feedback"))

            if is_feedback:
                if sub is not None and sc is not None:
                    fb_val = float(sc.final_score if sc.final_score is not None else (sc.ai_score or 0.0))
                    ws.cell(row=r, column=20, value=round(fb_val, 2))
                else:
                    ws.cell(row=r, column=20, value=None)
                continue

            reason = getattr(sc, "ai_reason", None) if sc is not None else None
            counts = _parse_grade_counts(reason)

            # Tulis jumlah SS di kolom H, J, L, N, P, R & pastikan rumus I, K, M, O, Q, S menunjuk baris r (bebas bug template)
            for letter, cnt_col, val_col, weight_str in _GRADE_COL_SPEC:
                cnt_letter = get_column_letter(cnt_col)
                if sub is not None:
                    c_val = counts[letter]
                    ws.cell(row=r, column=cnt_col, value=c_val if c_val > 0 else None)
                else:
                    ws.cell(row=r, column=cnt_col, value=None)
                ws.cell(row=r, column=val_col, value=f"=(G{r}/F{r})*{weight_str}*{cnt_letter}{r}")

            # Pastikan rumus kolom T konsisten & tidak melebihi nilai maksimal
            if sub is not None and sc is not None:
                jumlah_ss = int(tpl.get("jumlah_ss") or 0)
                nilai_maks = float(tpl.get("nilai_maks") or 0.0)
                final_item_score = float(sc.final_score if sc.final_score is not None else (sc.ai_score or 0.0))
                counts_sum = sum(counts.values())
                expected_from_counts = (
                    min(
                        nilai_maks,
                        (
                            (
                                counts["A"] * 1.0
                                + counts["B"] * 0.75
                                + counts["C"] * 0.5
                                + counts["D"] * 0.5
                                + counts["E"] * 0.25
                            )
                            / jumlah_ss
                        )
                        * nilai_maks,
                    )
                    if jumlah_ss > 0
                    else 0.0
                )
                counts_match = abs(round(expected_from_counts, 2) - round(final_item_score, 2)) <= 0.01
                if jumlah_ss > 0 and (counts_sum > 0 or final_item_score == 0.0) and counts_match:
                    ws.cell(row=r, column=20, value=f"=MIN(SUM(I{r},K{r},M{r},O{r},Q{r},S{r}),G{r})")
                else:
                    ws.cell(row=r, column=20, value=round(final_item_score, 2))
            else:
                ws.cell(row=r, column=20, value=f"=MIN(SUM(I{r},K{r},M{r},O{r},Q{r},S{r}),G{r})")

        # Tambahkan catatan penalti / nilai akhir secara rapi di baris kosong tepat di bawah blok TOTAL (tanpa geser baris)
        if sub is not None:
            penalty_val = float(getattr(sub, "auto_penalty_score", 0.0) or 0.0)
            raw_note = (getattr(sub, "auto_penalty_note", None) or "").strip()
            if penalty_val > 0 or raw_note:
                is_plag = "PLAGIARISME" in raw_note.upper()
                note_cell = ws.cell(
                    row=note_row,
                    column=2,
                    value=f"Penalti: -{penalty_val:g}  |  Catatan: {raw_note or '-'}",
                )
                note_cell.font = font_warn if is_plag else font_note
                note_cell.alignment = align_l
                fin_cell = ws.cell(
                    row=note_row,
                    column=20,
                    value=f"=MAX(0,ROUND(T{total_row}-{round(penalty_val, 2)},2))",
                )
                fin_cell.font = font_id
                fin_cell.alignment = align_r
                fin_cell.number_format = "0.00"
                lbl_cell = ws.cell(row=note_row, column=18, value="Nilai Akhir:")
                lbl_cell.font = font_id
                lbl_cell.alignment = align_r

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_sap_student_workbook_xlsx(
    student_info: dict,
    assignments_by_key: dict,
    submissions_by_key: dict,
) -> io.BytesIO:
    """Bangun 1 file Excel per praktikan berisi 4 sheet (MODUL 1..4), masing-masing berisi tabel JURNAL + TAKE HOME."""
    if GENERATOR_TEMPLATE_PATH.exists():
        return _build_sap_student_from_official_template(
            student_info=student_info,
            assignments_by_key=assignments_by_key,
            submissions_by_key=submissions_by_key,
        )
    wb = Workbook()
    # Hapus default sheet kosong setelah sheet pertama dibuat
    default_ws = wb.active

    thin = Side(border_style="thin", color="CBD5E1")
    border_id = Border(left=thin, right=thin, top=thin, bottom=thin)
    fill_id = PatternFill("solid", fgColor="F1F5F9")
    font_id = Font(name="Calibri", size=10, bold=True, color="0F172A")
    align_l = Alignment(horizontal="left", vertical="center")
    align_c = Alignment(horizontal="center", vertical="center")

    nim = student_info.get("nim") or "-"
    nama = student_info.get("nama") or "-"
    kelas = student_info.get("kelas") or "-"
    sap_user = student_info.get("sap_user") or "-"

    col_widths = {
        1: 3,   # A spacer
        2: 7,   # Unit
        3: 10,  # Exercise
        4: 7,   # Task
        5: 7,   # Poin
        6: 11,  # Jumlah SS
        7: 14,  # Nilai Maksimal
        8: 6, 9: 8,    # A
        10: 6, 11: 8,  # B
        12: 6, 13: 8,  # C
        14: 6, 15: 8,  # D
        16: 6, 17: 8,  # E
        18: 6, 19: 8,  # F
        20: 16, # Nilai Mahasiswa
    }

    for modul_num in (1, 2, 3, 4):
        ws = wb.create_sheet(title=f"MODUL {modul_num}")
        ws.views.sheetView[0].showGridLines = True

        # Baris 2: Identitas Praktikan (B2..T2)
        ws.row_dimensions[1].height = 8
        ws.row_dimensions[2].height = 22
        ws.merge_cells("B2:E2")
        ws["B2"] = f"NIM: {nim}"
        ws.merge_cells("F2:L2")
        ws["F2"] = f"Nama: {nama}"
        ws.merge_cells("M2:O2")
        ws["M2"] = f"Kelas: {kelas}"
        ws.merge_cells("P2:T2")
        ws["P2"] = f"User ID SAP: {sap_user}"
        for c in range(2, 21):
            cell = ws.cell(row=2, column=c)
            cell.font = font_id
            cell.fill = fill_id
            cell.border = border_id
            cell.alignment = align_l if c in (2, 6) else align_c

        jurnal_key = f"MODUL {modul_num} - JURNAL"
        th_key = f"MODUL {modul_num} - TAKE HOME"

        next_row = _write_generator_section(
            ws=ws,
            start_row=4,
            section_title=f"JURNAL MODUL {modul_num}",
            template_key=jurnal_key,
            assignment_obj=assignments_by_key.get(jurnal_key),
            submission_obj=submissions_by_key.get(jurnal_key),
        )

        # Jarak 2 baris kosong antara tabel JURNAL dan TAKE HOME
        _write_generator_section(
            ws=ws,
            start_row=next_row + 2,
            section_title=f"TAKE HOME MODUL {modul_num}",
            template_key=th_key,
            assignment_obj=assignments_by_key.get(th_key),
            submission_obj=submissions_by_key.get(th_key),
        )

        for col_idx, width in col_widths.items():
            ws.column_dimensions[get_column_letter(col_idx)].width = width

    wb.remove(default_ws)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_sap_all_students_zip(
    students_records: list[dict],
    assignments_by_key: dict,
) -> io.BytesIO:
    """Bundel semua file Excel per praktikan (4 sheet MODUL 1..4) ke dalam 1 file .zip."""
    zip_buf = io.BytesIO()
    used_names: set[str] = set()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rec in students_records:
            info = rec["student_info"]
            subs_by_key = rec["submissions_by_key"]
            xlsx_buf = build_sap_student_workbook_xlsx(info, assignments_by_key, subs_by_key)
            nim_part = _safe_filename_part(info.get("nim") or "", "tanpa_nim")
            name_part = _safe_filename_part(info.get("nama") or "", "praktikan")
            fname = f"rekap_SAP_{nim_part}_{name_part}.xlsx"
            if fname in used_names:
                suffix = 2
                while f"rekap_SAP_{nim_part}_{name_part}_{suffix}.xlsx" in used_names:
                    suffix += 1
                fname = f"rekap_SAP_{nim_part}_{name_part}_{suffix}.xlsx"
            used_names.add(fname)
            zf.writestr(fname, xlsx_buf.getvalue())
    zip_buf.seek(0)
    return zip_buf