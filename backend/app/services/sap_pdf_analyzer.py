import json
import os
import re
from pathlib import Path

import fitz  # PyMuPDF
from google import genai
from google.genai import types

from app.services.sap_calculator import calculate_sap_score, get_template

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

# Format wajib dari halaman Rules:
# KODEASISTEN_JURNALX_NAMA LENGKAP_NIM_KELAS (contoh: DIKA_JURNAL1_FAZRIEL_102042400039_24-03)
# KODEASISTEN_TAKEHOMEX_NAMA LENGKAP_NIM_KELAS (contoh: FZRL_TAKEHOME1_ANDHIKA_102042430022_24-01)
FILENAME_PATTERN = re.compile(
    r"^[A-Za-z0-9]+_(JURNAL|TAKEHOME)\d+_.+?_\d{8,14}_[A-Za-z0-9]+-[A-Za-z0-9]+\.pdf$",
    re.IGNORECASE,
)
NIM_PATTERN = re.compile(r"\b(\d{10,14})\b")


def extract_nim_from_filename(filename: str) -> str:
    match = NIM_PATTERN.search(filename or "")
    return match.group(1) if match else ""


def check_filename_format(filename: str) -> dict:
    base = Path(filename or "").name
    ok = bool(FILENAME_PATTERN.match(base))
    note = ""
    if not ok:
        note = (
            "Format nama file tidak sesuai aturan "
            "(seharusnya KODEASISTEN_JURNALX/TAKEHOMEX_NAMA_NIM_KELAS, tanpa spasi berlebih pada JURNALX/TAKEHOMEX "
            "dan kelas memakai tanda hubung seperti 26-01)."
        )
    return {"filename_ok": ok, "suggested_penalty": 0 if ok else 7, "note": note}


def render_pdf_pages_jpeg(pdf_bytes: bytes, max_pages: int = 36, dpi: int = 100) -> tuple[int, list[tuple[int, bytes]]]:
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    total_pages = len(doc)
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)

    # Lewati cover/tim penyusun/penutup yang biasanya ada di halaman 1-3 dan 2 halaman terakhir
    # jika total halaman cukup panjang (>= 8), supaya hemat token & lebih cepat.
    if total_pages >= 8:
        start_idx = 3  # mulai halaman 4 (Rules / awal konten)
        end_idx = total_pages - 2  # buang Reference & Terimakasih
    else:
        start_idx = 0
        end_idx = total_pages

    pages: list[tuple[int, bytes]] = []
    for idx in range(start_idx, min(end_idx, start_idx + max_pages)):
        page = doc.load_page(idx)
        pix = page.get_pixmap(matrix=mat, colorspace=fitz.csRGB, alpha=False)
        pages.append((idx + 1, pix.tobytes("jpeg", jpg_quality=72)))

    doc.close()
    return total_pages, pages


def _build_prompt(
    template_key: str,
    items: list[dict],
    filename: str,
    assume_explanation_ok: bool,
) -> str:
    item_lines = []
    for i, item in enumerate(items):
        if item.get("is_feedback"):
            continue
        item_lines.append(
            f"- index={i}: {item['label']} | target jumlah_ss={item['jumlah_ss']} | maks={item['nilai_maks']}"
        )
    items_block = "\n".join(item_lines)

    explanation_rule = (
        "Mode penilai: penjelasan tertulis TIDAK diwajibkan untuk screenshot yang sudah jelas. "
        "Jadi SS yang ada + full screen (terlihat taskbar tanggal/jam Windows) boleh masuk A; "
        "SS ada + terpotong (tanpa taskbar tanggal/jam) masuk B."
        if assume_explanation_ok
        else (
            "Mode penilai KETAT sesuai tabel KRITERIA NILAI:\n"
            "- A (1.00): SS ada + Full screen (taskbar jam/tanggal terlihat) + Penjelasan buatan mahasiswa ada\n"
            "- B (0.75): SS ada + Tidak full screen/terpotong + Penjelasan buatan mahasiswa ada\n"
            "- C (0.50): SS tidak ada + Penjelasan buatan mahasiswa ada\n"
            "- D (0.50): SS ada + Full screen (taskbar jam/tanggal terlihat) + Penjelasan buatan mahasiswa TIDAK ada (hanya teks soal template)\n"
            "- E (0.25): SS ada + Tidak full screen/terpotong + Penjelasan buatan mahasiswa TIDAK ada\n"
            "- F (0.00): Kosong / masih placeholder 'Steps.. Screenshot fullscreen..' tanpa SS dan tanpa penjelasan"
        )
    )

    return f"""Kamu adalah asisten praktikum Sistem Enterprise (SAP01 Fundamental) yang sangat teliti.
Tugasmu membaca seluruh halaman laporan PDF mahasiswa ({filename}) dan mengklasifikasikan setiap screenshot ke template: **{template_key}**.

Daftar item template yang WAJIB dipetakan (urut dari atas ke bawah sesuai alur laporan):
{items_block}

Catatan pemetaan penting untuk laporan SAP01:
- Pada beberapa PDF, bagian lanjutan tidak selalu mengulang nomor Exercise persis sama dengan Excel (contoh: di Take Home 1, bagian 'SYSTEM WIDE CONCEPTS' menampilkan judul 'Exercise 2-1' dan 'Exercise 2-2' yang di template Excel dipetakan berurutan ke Unit 3 · Ex 3-1, Ex 3-2, dan Ex 3-3; di Jurnal 1, bagian 'Navigating in the SAP System' dan 'Creating Favorites Using the Menu' dipetakan berurutan ke Ex 2-2 dan Ex 2-3). Cocokkan berdasarkan URUTAN bagian, Task, dan Poin!
- Halaman Cover, Tim Penyusun, Rules, Reference, dan Terimakasih bukan item penilaian.
- Perhatikan setiap screenshot: apakah taskbar Windows bawah (tanggal & jam) terlihat utuh (= full screen) atau terpotong (= tidak full screen).
- Cari **User ID SAP** mahasiswa (pola umum seperti `05SAP01K-21`, `05SCM5K-15`, dll.) yang biasanya muncul di layar Login, title bar `User Menu for ...`, `Maintain User Profile`, atau status bar kanan atas.

Aturan kategori A–F:
{explanation_rule}

Aturan output:
- Balas **HANYA JSON valid** tanpa markdown code fence.
- Total `A+B+C+D+E+F` pada setiap `index` diusahakan sama dengan `target jumlah_ss` item tersebut (jika ada langkah yang benar-benar kosong/placeholder, masukkan ke `F`).
- Jika ada halaman **Feedback** (khusus Take Home), cek apakah mahasiswa benar-benar mengisi feedback (bukan `...` kosong).

Skema JSON wajib:
{{
  "detected_sap_user_ids": ["05SAP01K-21"],
  "primary_sap_user_id": "05SAP01K-21",
  "non_fullscreen_pages": [13],
  "feedback_present": false,
  "suggested_feedback_score": 0,
  "summary": "Ringkasan singkat 2-3 kalimat dalam Bahasa Indonesia (temuan utama, bagian kosong, SS terpotong).",
  "rows": [
    {{
      "index": 0,
      "A": 0,
      "B": 0,
      "C": 0,
      "D": 0,
      "E": 0,
      "F": 0,
      "note": "catatan singkat halaman/temuan"
    }}
  ]
}}"""


def _strip_json_fence(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def analyze_sap_pdf(
    pdf_bytes: bytes,
    filename: str,
    template_key: str,
    assume_explanation_ok: bool = False,
) -> dict:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY belum diset di backend/.env")

    items = get_template(template_key)
    total_pages, rendered_pages = render_pdf_pages_jpeg(pdf_bytes)
    prompt = _build_prompt(template_key, items, filename, assume_explanation_ok)

    contents: list = [prompt]
    for page_num, img_bytes in rendered_pages:
        contents.append(f"Halaman {page_num}:")
        contents.append(types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"))

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=DEFAULT_MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            temperature=0.1,
            response_mime_type="application/json",
        ),
    )

    cleaned = _strip_json_fence(response.text)
    parsed = json.loads(cleaned)

    filename_check = check_filename_format(filename)
    detected_nim = extract_nim_from_filename(filename)

    non_full_pages = parsed.get("non_fullscreen_pages") or []
    suggested_penalty = filename_check["suggested_penalty"]
    if non_full_pages:
        suggested_penalty += 1

    has_feedback = any(i.get("is_feedback") for i in items)
    fb_score = float(parsed.get("suggested_feedback_score") or 0) if has_feedback else 0.0
    fb_score = max(0.0, min(5.0, fb_score))

    raw_rows = parsed.get("rows") or []
    calc = calculate_sap_score(
        template_key=template_key,
        row_entries=raw_rows,
        feedback_score=fb_score,
        penalty_points=suggested_penalty,
    )

    return {
        "template_key": template_key,
        "filename": filename,
        "total_pages": total_pages,
        "analyzed_pages": len(rendered_pages),
        "model_used": DEFAULT_MODEL,
        "assume_explanation_ok": assume_explanation_ok,
        "detected_nim": detected_nim,
        "detected_sap_user_ids": parsed.get("detected_sap_user_ids") or [],
        "primary_sap_user_id": parsed.get("primary_sap_user_id") or "",
        "filename_check": filename_check,
        "non_fullscreen_pages": non_full_pages,
        "feedback_present": bool(parsed.get("feedback_present")),
        "suggested_feedback_score": fb_score,
        "suggested_penalty": suggested_penalty,
        "summary": parsed.get("summary") or "",
        "rows": raw_rows,
        "calculation": calc,
    }