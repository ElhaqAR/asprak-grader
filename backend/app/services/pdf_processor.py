from pathlib import Path
import pymupdf

from app.config import PAGE_CACHE_DIR


def process_pdf(pdf_path: str | Path, submission_id: int, max_width: int = 1280) -> dict:
    pdf_path = Path(pdf_path)
    out_dir = PAGE_CACHE_DIR / f"submission_{submission_id}"
    out_dir.mkdir(parents=True, exist_ok=True)

    doc = pymupdf.open(pdf_path)
    image_paths: list[str] = []
    text_chunks: list[str] = []

    for idx, page in enumerate(doc, start=1):
        # Ekstrak teks halaman
        page_text = page.get_text("text").strip()
        if page_text:
            text_chunks.append(f"--- Halaman {idx} ---\n{page_text}")

        # Render halaman -> JPEG terkompresi
        rect = page.rect
        zoom = min(max_width / max(rect.width, 1), 2.0)
        mat = pymupdf.Matrix(zoom, zoom)
        pix = page.get_pixmap(matrix=mat, alpha=False)

        img_path = out_dir / f"page_{idx:02d}.jpg"
        pix.save(str(img_path), output="jpeg", jpg_quality=78)
        image_paths.append(str(img_path))

    page_count = len(doc)
    doc.close()

    return {
        "page_count": page_count,
        "image_paths": image_paths,
        "extracted_text": "\n\n".join(text_chunks),
    }