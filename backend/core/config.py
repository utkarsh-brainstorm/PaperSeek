from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _default_root() -> Path:
    if _is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS")).resolve()
    return Path(__file__).resolve().parent.parent.parent


def _default_install_dir() -> Path:
    if _is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


def _default_data_dir() -> Path:
    env_dir = os.environ.get("PAPERSEEK_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if _is_frozen():
        if os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        elif sys.platform == "darwin":
            base = Path.home() / "Library" / "Application Support"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
        return (base / "PaperSeek" / "data").resolve()
    return (_default_root() / "data").resolve()


@dataclass
class Settings:
    app_name: str = "PaperSeek"
    app_version: str = "1.1.0"
    host: str = "127.0.0.1"
    port: int = int(os.environ.get("PAPERSEEK_PORT", "8765"))
    root_dir: Path = field(default_factory=_default_root)
    install_dir: Path = field(default_factory=_default_install_dir)
    data_dir: Path = field(default_factory=_default_data_dir)
    # OCR & Processing defaults (hardware-aware; GPU auto-detected)
    ocr_engine: str = os.environ.get("PAPERSEEK_OCR_ENGINE", "auto")  # auto | paddle | tesseract
    ocr_lang: str = os.environ.get("PAPERSEEK_OCR_LANG", "hi+en")
    hardware_mode: str = os.environ.get("PAPERSEEK_HARDWARE_MODE", "auto")  # auto | dedicated | integrated | cpu
    use_gpu: bool = os.environ.get("PAPERSEEK_USE_GPU", "true").lower() == "true"
    worker_concurrency: int = int(os.environ.get("PAPERSEEK_WORKER_CONCURRENCY", "1"))
    render_dpi: int = int(os.environ.get("PAPERSEEK_RENDER_DPI", "200"))
    max_image_dim: int = int(os.environ.get("PAPERSEEK_MAX_IMAGE_DIM", "2400"))
    thumbnail_width: int = 480
    thumbnail_quality: int = 82
    enable_preprocessing: bool = True
    enable_entity_extraction: bool = True
    enable_clustering: bool = False  # Toggleable student/document clustering layer
    enable_experimental_classifier: bool = False  # Optional CPU ONNX 4-class doc classifier
    enable_experimental_extractor: bool = False   # Optional Aadhar/Samagra structured extractor
    # Optional local VLM endpoint (disabled by default, strictly local 127.0.0.1)
    vlm_enabled: bool = False
    vlm_endpoint: str = "http://127.0.0.1:11434/api/generate"
    vlm_model: str = ""

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def database_dir(self) -> Path:
        return self.data_dir / "database"

    @property
    def db_path(self) -> Path:
        return self.database_dir / "paperseek.db"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def experimental_models_dir(self) -> Path:
        # Prefer data_dir/models/experimental; fallback to root_dir/models/experimental for local dev
        primary = self.models_dir / "experimental"
        if primary.exists():
            return primary
        dev_fallback = self.root_dir / "models" / "experimental"
        if dev_fallback.exists():
            return dev_fallback
        return primary

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def trash_dir(self) -> Path:
        return self.data_dir / "trash"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def frontend_dist_dir(self) -> Path:
        return self.root_dir / "frontend" / "dist"

    def ensure_dirs(self) -> None:
        for d in (
            self.data_dir,
            self.projects_dir,
            self.database_dir,
            self.models_dir,
            self.cache_dir,
            self.logs_dir,
            self.trash_dir,
            self.backups_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()
