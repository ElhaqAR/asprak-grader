import time
from google.genai import errors as genai_errors
from pathlib import Path
from google import genai
from google.genai import types
from pydantic import BaseModel

from app.config import GEMINI_API_KEY, GEMINI_MODEL


class CriterionEvaluation(BaseModel):
    criterion_id: int
    criterion_name: str
    suggested_score: float
    reason: str


class GradingResult(BaseModel):
    fullscreen_all_ok: bool
    fullscreen_issue_pages: list[int]
    detected_identities: list[str]  # mis. user ID SAP atau suffix _4NimAkhir
    missing_or_wrong_steps: list[str]
    criteria_scores: list[CriterionEvaluation]
    overall_summary: str

def _generate_with_retry(client, contents):
    for attempt in range(3):
        try:
            return client.models.generate_content(
                model=GEMINI_MODEL,
                contents=contents,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=GradingResult,
                    temperature=0.1,
                ),
            )
        except genai_errors.ServerError:
            if attempt == 2:
                raise
            time.sleep(2 ** (attempt + 1))  # tunggu 2s, lalu 4s

def grade_with_gemini(
    image_paths: list[str],
    extracted_text: str,
    course_name: str,
    assignment_title: str,
    instructions: str | None,
    answer_key: str | None,
    criteria: list[dict],
    expected_identity: str | None = None,
) -> GradingResult:
    if not GEMINI_API_KEY or GEMINI_API_KEY == "your_gemini_api_key_here":
        raise ValueError("GEMINI_API_KEY belum diisi di backend/.env")

    client = genai.Client(api_key=GEMINI_API_KEY)

    criteria_lines = "\n".join(
        f"- ID {c['id']} | {c['name']} (skor maks {c['max_score']}): {c.get('ai_guideline') or '-'}"
        for c in criteria
    )

    prompt = f"""Kamu adalah asisten praktikum untuk mata kuliah "{course_name}".
Tugas yang dinilai: "{assignment_title}".

Instruksi tugas:
{instructions or "(tidak ada instruksi tambahan)"}

Kunci jawaban / referensi:
{answer_key or "(tidak ada kunci jawaban)"}

Identitas yang diharapkan pada screenshot (jika relevan, misal akun SAP atau suffix 4 digit NIM):
{expected_identity or "(tidak ditentukan)"}

Kriteria rubrik penilaian:
{criteria_lines}

Teks yang diekstrak dari PDF (jika ada):
{extracted_text[:12000] if extracted_text else "(PDF berisi gambar/screenshot saja)"}

Instruksi pemeriksaan:
1. Periksa setiap gambar halaman yang dilampirkan secara teliti.
2. Catat apakah semua screenshot bersifat full screen dengan tanggal dan waktu taskbar Windows terlihat jelas. Jika ada yang terpotong/tidak full screen, tulis nomor halamannya di `fullscreen_issue_pages`.
3. Ekstrak identitas yang tampak pada screenshot (mis. akun SAP seperti `05SCM5K-15` atau suffix tabel SQL seperti `_0122`) ke `detected_identities`.
4. Berikan saran skor (`suggested_score`, tidak boleh melebihi skor maks masing-masing kriteria) dan alasan singkat, objektif, berbahasa Indonesia di `criteria_scores`.
5. Jangan terlalu pelit atau terlalu longgar; nilai berdasarkan bukti nyata di gambar dan teks.
"""

    contents: list = [prompt]
    for img_path in image_paths:
        data = Path(img_path).read_bytes()
        contents.append(types.Part.from_bytes(data=data, mime_type="image/jpeg"))

    response = _generate_with_retry(client, contents)

    return GradingResult.model_validate_json(response.text)

def grade_code_with_gemini(
    source_code: str,
    run_result: dict,
    course_name: str,
    assignment_title: str,
    instructions: str | None,
    answer_key: str | None,
    criteria: list[dict],
) -> GradingResult:
    if not GEMINI_API_KEY or GEMINI_API_KEY == "your_gemini_api_key_here":
        raise ValueError("GEMINI_API_KEY belum diisi di backend/.env")

    client = genai.Client(api_key=GEMINI_API_KEY)

    criteria_lines = "\n".join(
        f"- ID {c['id']} | {c['name']} (skor maks {c['max_score']}): {c.get('ai_guideline') or '-'}"
        for c in criteria
    )

    laprak_status = (
        f"Ada ({run_result['laprak_filename']})"
        if run_result.get("laprak_found")
        else "TIDAK ADA file laprak (.pdf/.docx) di dalam ZIP"
    )

    prompt = f"""Kamu adalah asisten praktikum pemrograman C# untuk mata kuliah "{course_name}".
Tugas yang dinilai: "{assignment_title}".
Catatan: Jika instruksi soal menyebut "Java", anggap tetap C# (.NET).

Instruksi tugas:
{instructions or "(tidak ada instruksi tambahan)"}

Kunci jawaban / referensi output:
{answer_key or "(tidak ada kunci jawaban)"}

Kriteria rubrik penilaian:
{criteria_lines}

=== FILE & HASIL EKSEKUSI OTOMATIS (dotnet run) ===
File .cs ditemukan: {run_result.get('cs_files')}
Status Laprak: {laprak_status}
Berhasil compile & run: {run_result.get('run_ok')}
Timed out: {run_result.get('timed_out')}

STDOUT:
{run_result.get('stdout') or "(kosong)"}

STDERR:
{run_result.get('stderr') or "(kosong)"}

=== SOURCE CODE C# ===
{source_code[:16000] if source_code else "(tidak ada kode .cs)"}

=== TEKS LAPRAK (jika PDF) ===
{run_result.get('laprak_text') or "(kosong atau bukan PDF)"}

Instruksi penilaian:
1. Nilai setiap kriteria secara objektif berdasarkan bukti kode, hasil eksekusi `dotnet run`, dan keberadaan/isi laprak (gambar halaman laprak dilampirkan jika berbentuk PDF).
2. `suggested_score` tidak boleh melebihi skor maks masing-masing kriteria.
3. Toleransi perbedaan huruf besar/kecil atau pemisah desimal (`87,2` vs `87.2`) selama isi dan logika benar.
4. Set `fullscreen_all_ok` ke true jika tidak ada aturan screenshot full screen yang dilanggar di laprak, atau false jika screenshot laprak jelas terpotong.
5. Berikan alasan singkat, jelas, berbahasa Indonesia di tiap kriteria.
"""

    contents: list = [prompt]
    for img_path in run_result.get("laprak_image_paths", []):
        data = Path(img_path).read_bytes()
        contents.append(types.Part.from_bytes(data=data, mime_type="image/jpeg"))

    response = _generate_with_retry(client, contents)

    return GradingResult.model_validate_json(response.text)