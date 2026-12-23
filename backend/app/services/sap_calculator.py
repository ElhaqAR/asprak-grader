import json
from pathlib import Path

# Bobot resmi sesuai sheet KRITERIA NILAI (GENERATOR NILAI SE - 2026.xlsx)
WEIGHTS = {
    "A": 1.00,  # SS Ya,   Fullscreen Ya,    Penjelasan Ya
    "B": 0.75,  # SS Ya,   Fullscreen Tidak, Penjelasan Ya
    "C": 0.50,  # SS Tidak,Fullscreen Tidak, Penjelasan Ya
    "D": 0.50,  # SS Ya,   Fullscreen Ya,    Penjelasan Tidak
    "E": 0.25,  # SS Ya,   Fullscreen Tidak, Penjelasan Tidak
    "F": 0.00,  # SS Tidak,Fullscreen Tidak, Penjelasan Tidak
}

TEMPLATES_PATH = Path(__file__).resolve().parent.parent / "data" / "sap_templates.json"


def load_templates() -> dict[str, list[dict]]:
    if not TEMPLATES_PATH.exists():
        raise FileNotFoundError(f"Template SAP tidak ditemukan di: {TEMPLATES_PATH}")
    return json.loads(TEMPLATES_PATH.read_text(encoding="utf-8"))


def list_template_summaries() -> list[dict]:
    data = load_templates()
    summaries = []
    for key, items in data.items():
        summaries.append({
            "key": key,
            "item_count": len(items),
            "total_ss": sum(int(i.get("jumlah_ss", 0)) for i in items),
            "total_max": round(sum(float(i.get("nilai_maks", 0)) for i in items), 2),
        })
    return summaries


def get_template(template_key: str) -> list[dict]:
    data = load_templates()
    if template_key not in data:
        raise KeyError(f"Template '{template_key}' tidak ditemukan.")
    return data[template_key]


def calculate_sap_score(
    template_key: str,
    row_entries: list[dict],
    feedback_score: float = 0.0,
    penalty_points: float = 0.0,
) -> dict:
    """
    Menghitung skor SAP secara deterministik (bebas bug referensi baris Excel).

    row_entries: list dict berisi {"index": int, "A": int, "B": int, "C": int, "D": int, "E": int, "F": int}
    atau jika is_feedback=True cukup kirim feedback_score (0..nilai_maks).
    """
    template = get_template(template_key)
    entry_map = {int(e["index"]): e for e in row_entries}

    breakdown = []
    warnings = []
    raw_total = 0.0
    max_total = 0.0

    for idx, item in enumerate(template):
        nilai_maks = float(item["nilai_maks"])
        jumlah_ss = int(item["jumlah_ss"])
        max_total += nilai_maks

        if item.get("is_feedback"):
            clamped_fb = max(0.0, min(nilai_maks, float(feedback_score or 0.0)))
            raw_total += clamped_fb
            breakdown.append({
                "index": idx,
                "label": item["label"],
                "is_feedback": True,
                "jumlah_ss": 0,
                "nilai_maks": nilai_maks,
                "counts": {},
                "score": round(clamped_fb, 2),
            })
            continue

        entry = entry_map.get(idx, {})
        counts = {k: max(0, int(entry.get(k, 0) or 0)) for k in WEIGHTS}
        total_filled = sum(counts.values())

        if total_filled > jumlah_ss:
            warnings.append(
                f"{item['label']}: total SS terisi ({total_filled}) melebihi jumlah SS wajib ({jumlah_ss})."
            )

        if jumlah_ss > 0:
            per_ss = nilai_maks / jumlah_ss
            score = sum(per_ss * WEIGHTS[k] * counts[k] for k in WEIGHTS)
            # Cegah nilai melebihi nilai_maks bila input kelebihan
            score = min(score, nilai_maks)
        else:
            score = 0.0

        raw_total += score
        breakdown.append({
            "index": idx,
            "label": item["label"],
            "is_feedback": False,
            "jumlah_ss": jumlah_ss,
            "nilai_maks": nilai_maks,
            "counts": counts,
            "filled_ss": total_filled,
            "score": round(score, 2),
        })

    final_score = max(0.0, raw_total - float(penalty_points or 0.0))

    return {
        "template_key": template_key,
        "max_total": round(max_total, 2),
        "raw_total": round(raw_total, 2),
        "penalty_points": round(float(penalty_points or 0.0), 2),
        "final_score": round(final_score, 2),
        "warnings": warnings,
        "breakdown": breakdown,
    }


def check_sap_user_match(expected_sap_id: str | None, detected_sap_id: str | None) -> dict:
    """Bandingkan User ID SAP dari roster CSV vs yang terdeteksi di PDF."""
    exp = (expected_sap_id or "").strip().upper()
    det = (detected_sap_id or "").strip().upper()

    if not exp:
        return {"status": "no_roster", "is_mismatch": False, "message": "NIM belum ada di roster SAP."}
    if not det:
        return {"status": "not_detected", "is_mismatch": False, "message": "User ID SAP belum terdeteksi di PDF."}
    if exp == det:
        return {"status": "match", "is_mismatch": False, "message": f"User ID SAP cocok ({det})."}
    return {
        "status": "mismatch",
        "is_mismatch": True,
        "message": f"INDIKASI PLAGIARISME: terdaftar {exp}, terdeteksi {det}.",
    }