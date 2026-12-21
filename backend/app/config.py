import os
from pathlib import Path
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent

# encoding="utf-8-sig" otomatis membersihkan BOM jika .env disimpan dari PowerShell
load_dotenv(dotenv_path=BACKEND_DIR / ".env", encoding="utf-8-sig")

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

DATA_DIR = ROOT_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
PAGE_CACHE_DIR = DATA_DIR / "page_cache"
DB_PATH = DATA_DIR / "grader.db"

for directory in (DATA_DIR, UPLOADS_DIR, PAGE_CACHE_DIR):
    directory.mkdir(parents=True, exist_ok=True)