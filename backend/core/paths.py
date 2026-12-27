from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from backend.core.config import Settings, settings as default_settings

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif", ".webp"}
IMPORTABLE_EXTENSIONS = SUPPORTED_EXTENSIONS | {".zip"}


class PathSecurityError(ValueError):
    """Raised when a path fails traversal or boundary checks."""


def safe_join(base: Path, *parts: str) -> Path:
    """Resolve a path under base, preventing directory traversal."""
    base_resolved = base.resolve()
    candidate = base_resolved
    for part in parts:
        # Reject explicit parent traversal or absolute components
        if not part or part in (".", "..") or Path(part).is_absolute():
            raise PathSecurityError(f"Unsafe path component: {part!r}")
        candidate = candidate / part
    resolved = candidate.resolve()
    if resolved != base_resolved and not resolved.is_relative_to(base_resolved):
        raise PathSecurityError(f"Path escapes base directory: {resolved}")
    return resolved


def sanitize_filename(filename: str) -> str:
    """Produce a safe filename without directory separators or control chars."""
    name = Path(filename).name.strip()
    if not name or name in (".", ".."):
        return "document"
    # Normalize unicode, keep word chars, Devanagari, spaces, dots, hyphens
    name = unicodedata.normalize("NFC", name)
    # Remove path separators and dangerous chars
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        return "document"
    if len(name) > 180:
        stem = Path(name).stem[:150]
        ext = Path(name).suffix[:20]
        name = f"{stem}{ext}"
    return name


def make_slug(name: str, unique_id: str) -> str:
    """Create a filesystem-safe, collision-free folder name."""
    ascii_part = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", ascii_part).strip("_").lower()
    if not slug:
        slug = "item"
    slug = slug[:40]
    short_id = re.sub(r"[^a-zA-Z0-9]", "", unique_id)[:8]
    return f"{slug}_{short_id}"


def get_batch_dirs(
    project_folder: str,
    batch_folder: str,
    cfg: Settings = default_settings,
) -> dict[str, Path]:
    """Return and validate all managed directories for a batch."""
    proj_dir = safe_join(cfg.projects_dir, project_folder)
    batch_dir = safe_join(proj_dir, batch_folder)
    return {
        "root": batch_dir,
        "documents": safe_join(batch_dir, "documents"),
        "pages": safe_join(batch_dir, "pages"),
        "thumbnails": safe_join(batch_dir, "thumbnails"),
        "metadata": safe_join(batch_dir, "metadata"),
    }


def ensure_batch_dirs(
    project_folder: str,
    batch_folder: str,
    cfg: Settings = default_settings,
) -> dict[str, Path]:
    dirs = get_batch_dirs(project_folder, batch_folder, cfg)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs
