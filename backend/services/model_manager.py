from __future__ import annotations

import os
import shutil
import threading
from pathlib import Path
from typing import Any

from backend.core.config import Settings, settings as default_settings
from backend.services.hardware import detect_hardware

MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "PP-OCRv5_mobile_det",
        "title": "Text Detection (PP-OCRv5 Mobile)",
        "description": "Fast layout & line boundary detector for scanned pages and photos.",
        "approx_mb": 5,
        "packs": ["hi+en", "hi", "en"],
        "required": True,
    },
    {
        "id": "devanagari_PP-OCRv5_mobile_rec",
        "title": "Hindi + English Recognition (Devanagari PP-OCRv5)",
        "description": "Lightweight multilingual recognizer for Devanagari (Hindi), English, and numbers.",
        "approx_mb": 8,
        "packs": ["hi+en", "hi"],
        "required": False,
    },
    {
        "id": "en_PP-OCRv5_mobile_rec",
        "title": "English Recognition (EN PP-OCRv5 Mobile)",
        "description": "Ultra-lightweight recognizer optimized for English-only documents.",
        "approx_mb": 8,
        "packs": ["en"],
        "required": False,
    },
]

_setup_lock = threading.Lock()
_setup_state: dict[str, Any] = {
    "status": "idle",  # idle | running | completed | error
    "progress": 0,
    "message": "",
    "error": "",
    "language_pack": "hi+en",
    "hardware_mode": "auto",
}


def dir_size_bytes(path: Path) -> int:
    """Fast recursive directory size calculation via os.scandir."""
    if not path.exists():
        return 0
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    stack = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        continue
        except OSError:
            continue
    return total


def _is_model_populated(model_dir: Path) -> bool:
    if not model_dir.exists() or not model_dir.is_dir():
        return False
    # Check for weights / inference file (> 10 KB) so empty dirs don't count as installed
    for child in model_dir.rglob("*"):
        if child.is_file():
            try:
                if child.stat().st_size > 10_000:
                    return True
            except OSError:
                pass
    return False


def resolve_paddlex_home(cfg: Settings = default_settings) -> Path:
    """
    Determine which model cache directory holds PaddleX/PaddleOCR models.
    Reuses existing ~/.paddlex if models are already cached there; otherwise uses cfg.models_dir.
    """
    env_home = os.environ.get("PADDLE_PDX_CACHE_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()

    default_home = (Path.home() / ".paddlex").resolve()
    local_models_home = (cfg.models_dir / "paddlex").resolve()
    if (local_models_home / "official_models").exists() and any((local_models_home / "official_models").iterdir()):
        return local_models_home
    if (default_home / "official_models").exists() and any((default_home / "official_models").iterdir()):
        return default_home
    if getattr(__import__("sys"), "frozen", False):
        return local_models_home
    return default_home


def get_models_status(cfg: Settings = default_settings) -> dict[str, Any]:
    cache_home = resolve_paddlex_home(cfg)
    official_dir = cache_home / "official_models"

    # Also inspect secondary location (~/.paddlex or cfg.models_dir/paddlex) if extra models exist
    alt_official_dirs = [
        official_dir,
        (cfg.models_dir / "paddlex" / "official_models").resolve(),
        (Path.home() / ".paddlex" / "official_models").resolve(),
    ]

    models_out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    total_models_bytes = 0

    for item in MODEL_CATALOG:
        mid = item["id"]
        seen_ids.add(mid)
        found_dir: Path | None = None
        for d in alt_official_dirs:
            cand = d / mid
            if _is_model_populated(cand):
                found_dir = cand
                break
        size_b = dir_size_bytes(found_dir) if found_dir else 0
        total_models_bytes += size_b
        models_out.append(
            {
                "id": mid,
                "title": item["title"],
                "description": item["description"],
                "approx_mb": item["approx_mb"],
                "packs": item["packs"],
                "required": item["required"],
                "installed": found_dir is not None,
                "size_bytes": size_b,
                "path": str(found_dir) if found_dir else str(official_dir / mid),
            }
        )

    # Detect any additional cached PaddleX models (e.g. PP-OCRv6_medium_rec)
    for d in alt_official_dirs:
        if not d.exists():
            continue
        for sub in sorted(d.iterdir()):
            if sub.is_dir() and sub.name not in seen_ids and _is_model_populated(sub):
                seen_ids.add(sub.name)
                sz = dir_size_bytes(sub)
                total_models_bytes += sz
                models_out.append(
                    {
                        "id": sub.name,
                        "title": sub.name,
                        "description": "Additional locally cached OCR model",
                        "approx_mb": max(1, round(sz / (1024 * 1024))),
                        "packs": [],
                        "required": False,
                        "installed": True,
                        "size_bytes": sz,
                        "path": str(sub),
                    }
                )

    det_ready = any(m["id"] == "PP-OCRv5_mobile_det" and m["installed"] for m in models_out)
    hi_ready = any(m["id"] == "devanagari_PP-OCRv5_mobile_rec" and m["installed"] for m in models_out)
    en_ready = any(m["id"] == "en_PP-OCRv5_mobile_rec" and m["installed"] for m in models_out)

    with _setup_lock:
        state_copy = dict(_setup_state)

    return {
        "models_dir": str(official_dir),
        "paddlex_home": str(cache_home),
        "total_size_bytes": total_models_bytes,
        "ready_for_hi_en": det_ready and hi_ready,
        "ready_for_en": det_ready and (en_ready or hi_ready),
        "models": models_out,
        "setup_state": state_copy,
        "hardware_profile": detect_hardware(cfg.hardware_mode).to_dict(),
    }


def get_storage_breakdown(cfg: Settings = default_settings) -> dict[str, Any]:
    """Compute exact filesystem paths and disk space used across app, workspace data, and OCR models."""
    cfg.ensure_dirs()
    install_dir = cfg.install_dir
    # Avoid counting data/ recursively if running from source tree where data lives inside repo root
    app_bytes = 0
    if install_dir.exists():
        data_resolved = cfg.data_dir.resolve()
        for entry in install_dir.iterdir():
            try:
                if entry.resolve() == data_resolved:
                    continue
                if entry.name in (".git", "__pycache__", ".pytest_cache"):
                    continue
                app_bytes += dir_size_bytes(entry)
            except OSError:
                continue

    projects_bytes = dir_size_bytes(cfg.projects_dir)
    db_bytes = dir_size_bytes(cfg.database_dir)
    backups_bytes = dir_size_bytes(cfg.backups_dir)
    trash_bytes = dir_size_bytes(cfg.trash_dir)
    cache_bytes = dir_size_bytes(cfg.cache_dir)
    logs_bytes = dir_size_bytes(cfg.logs_dir)
    workspace_models_bytes = dir_size_bytes(cfg.models_dir)

    models_info = get_models_status(cfg)
    models_bytes = int(models_info["total_size_bytes"])
    workspace_bytes = projects_bytes + db_bytes + backups_bytes + trash_bytes + cache_bytes + logs_bytes + workspace_models_bytes

    try:
        disk_usage = shutil.disk_usage(str(cfg.data_dir))
        disk_free_bytes = disk_usage.free
        disk_total_bytes = disk_usage.total
    except OSError:
        disk_free_bytes = 0
        disk_total_bytes = 0

    return {
        "install_dir": str(install_dir),
        "install_size_bytes": app_bytes,
        "data_dir": str(cfg.data_dir),
        "data_size_bytes": workspace_bytes,
        "models_dir": models_info["models_dir"],
        "models_size_bytes": models_bytes,
        "total_app_and_data_bytes": app_bytes + workspace_bytes + (0 if str(cfg.models_dir) in models_info["models_dir"] else models_bytes),
        "disk_free_bytes": disk_free_bytes,
        "disk_total_bytes": disk_total_bytes,
        "breakdown": {
            "projects_bytes": projects_bytes,
            "database_bytes": db_bytes,
            "backups_bytes": backups_bytes,
            "trash_bytes": trash_bytes,
            "cache_bytes": cache_bytes,
            "logs_bytes": logs_bytes,
        },
        "models": models_info["models"],
    }


def start_model_setup(
    *,
    language_pack: str = "hi+en",
    hardware_mode: str = "auto",
    cfg: Settings = default_settings,
) -> dict[str, Any]:
    """
    Download and verify the selected lightweight PaddleOCR models on demand
    into the configured models cache directory without bloating the app installer.
    """
    with _setup_lock:
        if _setup_state["status"] == "running":
            return dict(_setup_state)
        _setup_state.update(
            {
                "status": "running",
                "progress": 5,
                "message": "Preparing OCR model directory...",
                "error": "",
                "language_pack": language_pack,
                "hardware_mode": hardware_mode,
            }
        )

    cache_home = resolve_paddlex_home(cfg)
    cache_home.mkdir(parents=True, exist_ok=True)
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(cache_home)
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"

    def _runner() -> None:
        try:
            hw = detect_hardware(hardware_mode)
            rec_model = (
                "en_PP-OCRv5_mobile_rec"
                if language_pack == "en"
                else "devanagari_PP-OCRv5_mobile_rec"
            )
            with _setup_lock:
                _setup_state.update(
                    {
                        "progress": 20,
                        "message": f"Fetching PP-OCRv5_mobile_det & {rec_model} ({hw.paddle_device})...",
                    }
                )

            from paddleocr import PaddleOCR

            kwargs: dict[str, Any] = {
                "text_detection_model_name": "PP-OCRv5_mobile_det",
                "text_recognition_model_name": rec_model,
                "use_doc_orientation_classify": False,
                "use_doc_unwarping": False,
                "use_textline_orientation": False,
                "enable_mkldnn": False,
                "device": hw.paddle_device,
            }
            inst = PaddleOCR(**kwargs)
            del inst

            with _setup_lock:
                _setup_state.update(
                    {
                        "status": "completed",
                        "progress": 100,
                        "message": f"Models ready for {language_pack.upper()} ({hw.resolved_label}).",
                    }
                )
        except Exception as exc:
            with _setup_lock:
                _setup_state.update(
                    {
                        "status": "error",
                        "progress": 0,
                        "message": "Model setup failed",
                        "error": str(exc),
                    }
                )

    threading.Thread(target=_runner, name="PaperSeekModelSetup", daemon=True).start()
    with _setup_lock:
        return dict(_setup_state)


def delete_cached_model(model_id: str, cfg: Settings = default_settings) -> bool:
    clean_name = Path(model_id).name
    if not clean_name or clean_name in (".", ".."):
        return False
    removed = False
    for d in (
        resolve_paddlex_home(cfg) / "official_models",
        cfg.models_dir / "paddlex" / "official_models",
        Path.home() / ".paddlex" / "official_models",
    ):
        target = d / clean_name
        if target.exists() and target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            removed = True
    return removed


def empty_trash_and_cache(cfg: Settings = default_settings) -> int:
    freed = 0
    for target in (cfg.trash_dir, cfg.cache_dir / "exports", cfg.cache_dir / "uploads"):
        if target.exists():
            freed += dir_size_bytes(target)
            shutil.rmtree(target, ignore_errors=True)
            target.mkdir(parents=True, exist_ok=True)
    return freed
