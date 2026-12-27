from __future__ import annotations

from pathlib import Path
from PIL import Image


def generate_thumbnail(
    image_path: Path,
    thumb_path: Path,
    width: int = 480,
    quality: int = 82,
) -> tuple[int, int]:
    """Generate a compact WebP thumbnail and return (orig_width, orig_height)."""
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(image_path) as img:
        orig_w, orig_h = img.size
        rgb = img.convert("RGB")
        if orig_w > width:
            target_h = max(1, int(orig_h * (width / float(orig_w))))
            rgb = rgb.resize((width, target_h), Image.Resampling.LANCZOS)
        rgb.save(thumb_path, format="WEBP", quality=quality, method=4)
        return orig_w, orig_h


def compute_dhash(image_path: Path, hash_size: int = 8) -> str:
    """Compute a 64-bit perceptual difference hash (dHash) for near-duplicate page detection."""
    try:
        with Image.open(image_path) as img:
            gray = img.convert("L").resize(
                (hash_size + 1, hash_size), Image.Resampling.BILINEAR
            )
            pixels = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
        bits = []
        for row in range(hash_size):
            offset = row * (hash_size + 1)
            for col in range(hash_size):
                bits.append(1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
        val = 0
        for b in bits:
            val = (val << 1) | b
        return f"{val:016x}"
    except Exception:
        return ""
