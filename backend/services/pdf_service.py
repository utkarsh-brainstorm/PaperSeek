from __future__ import annotations

import hashlib
import mimetypes
import shutil
from dataclasses import dataclass
from pathlib import Path

import pymupdf as fitz
from PIL import ExifTags, Image, ImageOps, ImageSequence

from backend.core.paths import SUPPORTED_EXTENSIONS

MIME_MAP = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".tiff": "image/tiff",
    ".tif": "image/tiff",
    ".webp": "image/webp",
}


@dataclass
class RenderedPage:
    page_number: int
    image_path: Path
    width: int
    height: int
    embedded_text: str = ""


def compute_file_hash(file_path: Path) -> str:
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def detect_mime_type(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext in MIME_MAP:
        return MIME_MAP[ext]
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def validate_document_file(file_path: Path) -> tuple[bool, str]:
    if not file_path.exists() or not file_path.is_file():
        return False, "File does not exist"
    ext = file_path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        return False, f"Unsupported file format: {ext}"
    size = file_path.stat().st_size
    if size <= 0:
        return False, "File is empty (0 bytes)"

    try:
        if ext == ".pdf":
            with fitz.open(str(file_path)) as doc:
                if doc.page_count <= 0:
                    return False, "PDF contains 0 pages"
        else:
            with Image.open(file_path) as img:
                img.verify()
    except Exception as exc:
        return False, f"Corrupted or unreadable file: {exc}"

    return True, "ok"


def render_document_pages(
    source_path: Path,
    pages_dir: Path,
    doc_id: str,
    dpi: int = 200,
    max_dim: int = 2400,
) -> list[RenderedPage]:
    """Render PDF pages or image frames into normalized PNG files."""
    pages_dir.mkdir(parents=True, exist_ok=True)
    ext = source_path.suffix.lower()
    rendered: list[RenderedPage] = []

    if ext == ".pdf":
        with fitz.open(str(source_path)) as pdf:
            for idx in range(pdf.page_count):
                page = pdf.load_page(idx)
                page_num = idx + 1
                rect = page.rect
                scale = dpi / 72.0
                # Cap max dimension to keep memory bounded
                longest = max(rect.width * scale, rect.height * scale, 1.0)
                if longest > max_dim:
                    scale = scale * (max_dim / longest)
                matrix = fitz.Matrix(scale, scale)
                pix = page.get_pixmap(matrix=matrix, alpha=False)
                out_path = pages_dir / f"{doc_id}_p{page_num:04d}.png"
                pix.save(str(out_path))
                embedded_text = (page.get_text("text") or "").strip()
                rendered.append(
                    RenderedPage(
                        page_number=page_num,
                        image_path=out_path,
                        width=pix.width,
                        height=pix.height,
                        embedded_text=embedded_text,
                    )
                )
        return rendered

    # Image file (supports single-frame images and multi-page TIFFs)
    with Image.open(source_path) as img:
        n_frames = getattr(img, "n_frames", 1)
        exif = img.getexif()
        orientation = exif.get(274, 1) if exif else 1  # 274 = Orientation
        w, h = img.size

        # Fast path: upright single-frame image within max_dim -> copy directly (~2ms vs 9.6s PNG re-encode)
        if (
            n_frames == 1
            and orientation in (None, 1)
            and max(w, h) <= max_dim
            and ext in (".jpg", ".jpeg", ".png", ".webp")
        ):
            out_path = pages_dir / f"{doc_id}_p0001{ext}"
            shutil.copy2(str(source_path), str(out_path))
            return [
                RenderedPage(
                    page_number=1,
                    image_path=out_path,
                    width=w,
                    height=h,
                    embedded_text="",
                )
            ]

        for idx, frame in enumerate(ImageSequence.Iterator(img)):
            page_num = idx + 1
            frame_rgb = ImageOps.exif_transpose(frame).convert("RGB")
            fw, fh = frame_rgb.size
            if max(fw, fh) > max_dim:
                ratio = max_dim / float(max(fw, fh))
                frame_rgb = frame_rgb.resize(
                    (max(1, int(fw * ratio)), max(1, int(fh * ratio))),
                    Image.Resampling.LANCZOS,
                )
                fw, fh = frame_rgb.size
            if ext in (".jpg", ".jpeg"):
                out_path = pages_dir / f"{doc_id}_p{page_num:04d}.jpg"
                frame_rgb.save(out_path, format="JPEG", quality=94)
            else:
                out_path = pages_dir / f"{doc_id}_p{page_num:04d}.png"
                frame_rgb.save(out_path, format="PNG", compress_level=1)
            rendered.append(
                RenderedPage(
                    page_number=page_num,
                    image_path=out_path,
                    width=fw,
                    height=fh,
                    embedded_text="",
                )
            )
    return rendered
