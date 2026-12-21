import io
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from app.models import Assignment, Submission


def build_gradebook_xlsx(assignment: Assignment, submissions: list[Submission]) -> io.BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Rekap Nilai"

    criteria = sorted(assignment.criteria, key=lambda c: c.order_index)
    headers = ["NIM", "Nama", "Kelas", "Nama File", "Status"]
    headers += [c.name for c in criteria]
    headers += ["Penalti", "Nilai Akhir", "Catatan Asisten"]

    ws.append(headers)
    header_fill = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for sub in submissions:
        score_map = {s.criterion_id: (s.final_score if s.final_score is not None else s.ai_score) for s in sub.scores}
        row = [
            sub.nim or "-",
            sub.student_name or "-",
            sub.class_name or "-",
            sub.original_filename,
            sub.status,
        ]
        row += [score_map.get(c.id, "") for c in criteria]
        row += [
            sub.auto_penalty_score,
            sub.final_score if sub.final_score is not None else "",
            sub.assistant_note or sub.auto_penalty_note or "",
        ]
        ws.append(row)

    for col in ws.columns:
        max_len = max(len(str(cell.value or "")) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 45)

    buffer = io.BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer