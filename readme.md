# Asprak Grader

Aplikasi web **localhost** bergaya *split-screen grading studio* untuk membantu asisten praktikum memeriksa, memberi nilai awal berbasis AI (*human-in-the-loop*), mereview secara manual, dan mengekspor rekap nilai praktikan ke Excel (`.xlsx`).

Mendukung dua jenis tugas dalam satu workspace:
- **Tugas Kode (C# / .NET 10):** otomatis ekstrak `.zip`/`.cs`, menjalankan `dotnet run`, menampilkan *source code* & *terminal output*, membaca *laprak* (`.pdf`/`.docx`), lalu memberi skor draf sesuai rubrik.
- **Tugas Dokumen / Screenshot (PDF):** merender halaman PDF ke gambar terkompresi (PyMuPDF) dan menilainya menggunakan **Gemini Vision** (misalnya untuk praktikum SBD / DBeaver atau SCM / SAP GUI).

## Fitur Utama

- **Course & Rubric Manager:** buat dan edit mata kuliah, modul/tugas, panduan AI, bobot (`weight`), dan nilai maksimal per kriteria.
- **Validasi Nama File & Penalti Otomatis:** ekstraksi identitas (NIM, Nama, Kelas) menggunakan *regex* dan perhitungan penalti otomatis (salah format nama atau keterlambatan).
- **Hybrid Grading Pipeline:**
  1. Validasi aturan deterministik (ekstensi, regex, penalti)
  2. Eksekusi kode C# (`dotnet run --nologo` dengan batas waktu 25 detik) atau konversi halaman PDF ke gambar
  3. Penilaian draf terstruktur (*structured JSON output*) via Google Gemini API (`google-genai` + Pydantic) dengan mekanisme *retry/backoff*
  4. **Human-in-the-Loop Review:** asisten tetap bisa mengubah skor per kriteria dan menambahkan catatan; penalti persentase dihitung ulang otomatis dari skor terbaru
- **Split-Screen Review UI:** antrean submission di kiri, pratinjau `Kode & Output` atau halaman PDF di tengah, dan rubrik + skor akhir *real-time* di kanan.
- **Export Excel (`.xlsx`):** unduh rekap nilai dinamis sesuai kriteria tiap modul menggunakan `openpyxl`.

## Tech Stack

- **Backend:** Python 3.11+, FastAPI, SQLAlchemy 2.0, SQLite, PyMuPDF, Pydantic, `google-genai`, `openpyxl`
- **Frontend:** React (Vite), Tailwind CSS v4, `lucide-react`
- **Code Runner:** .NET SDK 10 (`dotnet run`)

## Prasyarat

Pastikan software berikut sudah terpasang di perangkat:
- [Git](https://www.google.com/search?q=https%3A%2F%2Fgit-scm.com%2F)
- [Python 3.11+](https://www.google.com/search?q=https%3A%2F%2Fwww.python.org%2Fdownloads%2F)
- [Node.js](https://www.google.com/search?q=https%3A%2F%2Fnodejs.org%2F) (LTS / v20+)
- [.NET SDK 10](https://www.google.com/search?q=https%3A%2F%2Fdotnet.microsoft.com%2Fdownload) *(wajib hanya jika menggunakan runner C#; tidak diperlukan untuk grading PDF saja)*
- API Key gratis dari [Google AI Studio](https://aistudio.google.com/apikey)

## Cara Instalasi (Lokal)

### 1. Clone Repository

```bash
git clone https://github.com/ElhaqAR/asprak-grader.git
cd asprak-grader
```

### 2. Setup Backend

**Windows (PowerShell):**
```powershell
cd backend
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```
> Jika PowerShell menolak `Activate.ps1`, jalankan dulu:
> ```powershell
> Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
> ```

**macOS / Linux:**
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### 3. Konfigurasi API Key

Buka file `backend/.env` lalu isi `GEMINI_API_KEY` dengan API key milikmu sendiri (tanpa tanda kutip):

```env
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite
```

> **Penting:** Jangan pernah membagikan atau melakukan *commit* file `backend/.env` ke GitHub. File ini sudah masuk ke `.gitignore`. Kuota gratis Google AI Studio dihitung per proyek, jadi setiap pengguna wajib memakai API key masing-masing.

### 4. Setup Frontend

Buka terminal baru dari folder root repository:

```bash
cd frontend
npm install
```

## Menjalankan Aplikasi

Jalankan **2 terminal** secara bersamaan:

**Terminal 1 — Backend (`backend/` dengan venv aktif):**
```bash
uvicorn app.main:app --reload
```
Cek status backend di `http://127.0.0.1:8000/api/health` (dokumentasi Swagger tersedia di `http://127.0.0.1:8000/docs`).

**Terminal 2 — Frontend (`frontend/`):**
```bash
npm run dev
```
Buka aplikasi di browser pada `http://localhost:5173`. Database SQLite (`data/grader.db`) dan folder `data/` akan dibuat otomatis saat backend pertama kali dijalankan.

## Alur Penggunaan Singkat

1. Tambah **Mata Kuliah** (tentukan ekstensi yang diizinkan seperti `.zip,.cs` atau `.pdf`, regex nama file opsional, dan aturan penalti).
2. Tambah **Modul / Tugas** beserta instruksi soal dan kriteria rubrik (`Nama`, `Maks`, `Bobot`, serta panduan penilaian AI).
3. Klik **Upload File** dan pilih file submission per praktikan (bisa banyak file sekaligus).
4. Jalankan **Grading AI**, periksa kode/output atau halaman PDF di panel tengah, koreksi nilai bila perlu, lalu klik **Simpan Review**.
5. Klik **Export Excel** untuk mengunduh file rekap `.xlsx`.

### Catatan Format Upload ZIP
- Upload **ZIP per praktikan**, bukan ZIP arsip utama dari LMS (saat ini runner hanya mengekstrak satu lapis ZIP).
- File `.cs` tunggal didukung langsung, tetapi format `.rar` / `.7z` belum didukung (ekstrak dan kompres ulang ke `.zip`).
- Jika laporan praktikum (`.pdf` / `.docx`) dikirim terpisah di luar `.zip` praktikan, masukkan file tersebut ke dalam `.zip` yang sama sebelum di-upload agar dinilai bersamaan.

## Struktur Folder Singkat

```text
asprak-grader/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── config.py
│   │   ├── database.py
│   │   ├── models.py
│   │   ├── routers/         # courses, assignments, submissions
│   │   └── services/        # file_validator, pdf_processor, code_runner, gemini_grader, excel_exporter
│   ├── .env.example
│   └── requirements.txt
└── frontend/
    └── src/
        ├── App.jsx
        ├── api.js
        └── index.css
```

## Keterbatasan Saat Ini & Roadmap

Proyek ini dibuat untuk kebutuhan localhost asisten praktikum. Beberapa hal yang belum diimplementasikan (dan masuk ke rencana pengembangan):
- **Tanpa isolasi sandbox kode:** `dotnet run` dieksekusi langsung di mesin host. Hanya gunakan untuk kode tepercaya/praktikum di lingkungan lokal.
- **Belum ada benchmark akurasi AI:** belum ada dataset evaluasi terukur untuk membandingkan skor draf AI vs skor manual asisten.
- **Belum ada autentikasi & deployment cloud:** ditujukan untuk penggunaan single-user di localhost.
- **Roadmap fitur:** lampiran laprak terpisah per submission, dukungan `.rar`/nested ZIP, toggle abaikan penalti per submission, dan import CSV *roster* mahasiswa untuk pengecekan ID akun.
