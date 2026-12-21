import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
import json

from app.config import PAGE_CACHE_DIR
from app.services.pdf_processor import process_pdf

SKIP_DIRS = {"bin", "obj", "__macosx", ".vs", ".git"}
SKIP_CS_FILES = {"assemblyinfo.cs", "globalusings.g.cs"}


def _safe_extract_zip(zip_path: Path, target_dir: Path) -> None:
    target_resolved = target_dir.resolve()
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            member_path = (target_dir / member.filename).resolve()
            if not str(member_path).startswith(str(target_resolved)):
                continue  # cegah Zip Slip / path traversal
            zf.extract(member, target_dir)


def extract_and_run_csharp(submission_path: str | Path, submission_id: int) -> dict:
    sub_path = Path(submission_path)
    extract_dir = PAGE_CACHE_DIR / f"submission_{submission_id}" / "extracted"
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    if sub_path.suffix.lower() == ".zip":
        _safe_extract_zip(sub_path, extract_dir)
    elif sub_path.suffix.lower() == ".cs":
        shutil.copy2(sub_path, extract_dir / sub_path.name)
    else:
        return {
            "source_code": "",
            "cs_files": [],
            "laprak_found": False,
            "laprak_filename": None,
            "laprak_image_paths": [],
            "laprak_text": "",
            "run_ok": False,
            "stdout": "",
            "stderr": f"Format file tidak didukung untuk runner C#: {sub_path.suffix}",
            "timed_out": False,
        }

    cs_files: list[Path] = []
    laprak_files: list[Path] = []

    for f in extract_dir.rglob("*"):
        if not f.is_file():
            continue
        parts_lower = {p.lower() for p in f.relative_to(extract_dir).parts[:-1]}
        if parts_lower & SKIP_DIRS:
            continue
        ext = f.suffix.lower()
        if ext == ".cs" and f.name.lower() not in SKIP_CS_FILES and not f.name.lower().endswith(".assemblyattributes.cs"):
            cs_files.append(f)
        elif ext in {".pdf", ".docx"}:
            laprak_files.append(f)

    source_chunks = []
    for cs in sorted(cs_files):
        text = cs.read_text(encoding="utf-8", errors="replace")
        source_chunks.append(f"// === {cs.name} ===\n{text}")
    combined_source = "\n\n".join(source_chunks)

    # Proses laprak jika PDF (maks 10 halaman pertama agar hemat token)
    laprak_filename = laprak_files[0].name if laprak_files else None
    laprak_image_paths: list[str] = []
    laprak_text = ""
    if laprak_files and laprak_files[0].suffix.lower() == ".pdf":
        pdf_info = process_pdf(laprak_files[0], submission_id)
        laprak_image_paths = pdf_info["image_paths"][:10]
        laprak_text = pdf_info["extracted_text"][:6000]

    # Jalankan kode C# di folder proyek sementara .NET 10
    run_ok = False
    stdout = ""
    stderr = ""
    timed_out = False

    if cs_files:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csproj = """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net10.0</TargetFramework>
    <ImplicitUsings>enable</ImplicitUsings>
    <Nullable>disable</Nullable>
  </PropertyGroup>
</Project>
"""
            (tmp_dir / "GraderRun.csproj").write_text(csproj, encoding="utf-8")
            for idx, cs in enumerate(cs_files):
                dest_name = cs.name if not (tmp_dir / cs.name).exists() else f"{idx}_{cs.name}"
                shutil.copy2(cs, tmp_dir / dest_name)

            try:
                proc = subprocess.run(
                    ["dotnet", "run", "--nologo", "--project", str(tmp_dir / "GraderRun.csproj")],
                    input="\n\n",
                    text=True,
                    capture_output=True,
                    timeout=25,
                    encoding="utf-8",
                    errors="replace",
                )
                stdout = (proc.stdout or "").strip()
                stderr = (proc.stderr or "").strip()
                run_ok = proc.returncode == 0
            except subprocess.TimeoutExpired:
                timed_out = True
                stderr = "Eksekusi melebihi batas waktu (25 detik) — kemungkinan infinite loop atau menunggu input."
            except FileNotFoundError:
                stderr = "Perintah `dotnet` tidak ditemukan."
    else:
        stderr = "Tidak ada file .cs ditemukan di dalam submission."

    result_payload = {
        "source_code": combined_source,
        "cs_files": [c.name for c in cs_files],
        "laprak_found": bool(laprak_files),
        "laprak_filename": laprak_filename,
        "laprak_image_paths": laprak_image_paths,
        "laprak_text": laprak_text,
        "run_ok": run_ok,
        "stdout": stdout,
        "stderr": stderr,
        "timed_out": timed_out,
    }

    cache_file = PAGE_CACHE_DIR / f"submission_{submission_id}" / "code_result.json"
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps(result_payload, ensure_ascii=False), encoding="utf-8")

    return result_payload

    return {
        "source_code": combined_source,
        "cs_files": [c.name for c in cs_files],
        "laprak_found": bool(laprak_files),
        "laprak_filename": laprak_filename,
        "laprak_image_paths": laprak_image_paths,
        "laprak_text": laprak_text,
        "run_ok": run_ok,
        "stdout": stdout,
        "stderr": stderr,
        "timed_out": timed_out,
    }