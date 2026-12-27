import io
import json
import re
from typing import Iterable

from openpyxl import Workbook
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