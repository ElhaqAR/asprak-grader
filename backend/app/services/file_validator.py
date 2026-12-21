import json
import re
from pathlib import Path


def validate_submission_filename(
    filename: str,
    allowed_ext: str,
    filename_regex: str | None,
    penalty_rules_json: str = "[]",
    is_late: bool = False,
) -> dict:
    path = Path(filename)
    ext = path.suffix.lower()
    stem = path.stem

    allowed_list = [e.strip().lower() for e in allowed_ext.split(",") if e.strip()]
    ext_valid = (not allowed_list) or (ext in allowed_list)

    regex_valid = True
    extracted = {"nim": None, "student_name": None, "class_name": None}
    if filename_regex:
        match = re.fullmatch(filename_regex, stem)
        if match:
            groups = match.groupdict()
            extracted["nim"] = groups.get("nim")
            extracted["student_name"] = groups.get("name")
            extracted["class_name"] = groups.get("class_name")
        else:
            regex_valid = False

    try:
        rules = json.loads(penalty_rules_json or "[]")
    except json.JSONDecodeError:
        rules = []

    penalties = []
    for rule in rules:
        rule_name = rule.get("rule")
        if rule_name == "wrong_extension" and not ext_valid:
            penalties.append(rule)
        elif rule_name == "wrong_filename" and not regex_valid:
            penalties.append(rule)
        elif rule_name == "late" and is_late:
            penalties.append(rule)

    notes = []
    if not ext_valid:
        notes.append(f"Ekstensi salah ({ext}), wajib {allowed_ext}.")
    if not regex_valid:
        notes.append("Format penamaan file tidak sesuai aturan.")
    if is_late:
        notes.append("Pengumpulan terlambat.")

    return {
        "ext_valid": ext_valid,
        "regex_valid": regex_valid,
        "extracted": extracted,
        "triggered_penalties": penalties,
        "note": " ".join(notes) if notes else None,
    }