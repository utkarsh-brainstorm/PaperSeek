from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _resolve_desktop_log_path() -> Path:
    import tempfile

    data_dir_arg = ""
    for idx, arg in enumerate(sys.argv):
        if arg == "--data-dir" and idx + 1 < len(sys.argv):
            data_dir_arg = sys.argv[idx + 1]
            break
        if arg.startswith("--data-dir="):
            data_dir_arg = arg.split("=", 1)[1]
            break

    base_dir_str = data_dir_arg or os.environ.get("PAPERSEEK_DATA_DIR", "").strip()
    if base_dir_str:
        base_dir = Path(base_dir_str).expanduser().resolve()
    elif getattr(sys, "frozen", False):
        if os.name == "nt":
            root = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local")))
        elif sys.platform == "darwin":
            root = Path.home() / "Library" / "Application Support"
        else:
            root = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share")))
        base_dir = (root / "PaperSeek" / "data").resolve()
    else:
        base_dir = Path(__file__).resolve().parent.parent / "data"

    try:
        logs_dir = base_dir / "logs"
        logs_dir.mkdir(parents=True, exist_ok=True)
        return logs_dir / "paperseek_desktop.log"
    except Exception:
        return Path(tempfile.gettempdir()) / "paperseek_desktop.log"


def _ensure_std_streams() -> None:
    """Windows PyInstaller GUI builds (console=False) set sys.stdout/stderr to None; redirect safely to a log file."""
    import faulthandler

    if sys.stdout is not None and sys.stderr is not None:
        return

    log_path = _resolve_desktop_log_path()
    try:
        log_fh = open(log_path, "a", encoding="utf-8", errors="replace", buffering=1)
    except Exception:
        import io

        log_fh = io.StringIO()

    if sys.stdout is None:
        sys.stdout = log_fh
    if sys.stderr is None:
        sys.stderr = log_fh
    try:
        faulthandler.enable(file=sys.stderr, all_threads=True)
    except Exception:
        pass


def _show_fatal_error(exc: BaseException) -> None:
    import traceback

    msg = f"PaperSeek failed to start:\n\n{type(exc).__name__}: {exc}\n\nDetails were written to:\n{_resolve_desktop_log_path()}"
    try:
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
    except Exception:
        pass

    if os.name == "nt" and "--headless" not in sys.argv and "--ocr-subprocess" not in sys.argv:
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, msg, "PaperSeek Startup Error", 0x10)
        except Exception:
            pass


def main() -> None:
    multiprocessing.freeze_support()
    _ensure_std_streams()

    try:
        # Fast isolated GPU OCR child-process entrypoint (works cleanly in frozen bundles too)
        if "--ocr-subprocess" in sys.argv:
            idx = sys.argv.index("--ocr-subprocess")
            sub_argv = sys.argv[idx + 1 :]
            from backend.services.ocr_worker_proc import main as ocr_sub_main

            ocr_sub_main(sub_argv)
            return

        parser = argparse.ArgumentParser(description="Launch PaperSeek Desktop or Web Server")
        parser.add_argument(
            "--headless",
            action="store_true",
            help="Run only the local FastAPI web server without opening a pywebview desktop window",
        )
        parser.add_argument("--port", type=int, default=8765, help="Local port (127.0.0.1)")
        parser.add_argument("--data-dir", type=str, default="", help="Override data storage directory")
        args = parser.parse_args()

        if args.data_dir:
            os.environ["PAPERSEEK_DATA_DIR"] = str(Path(args.data_dir).expanduser().resolve())
        os.environ["PAPERSEEK_PORT"] = str(args.port)
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

        if args.headless:
            import uvicorn
            from backend.core.config import settings
            from backend.main import create_app

            settings.port = args.port
            app = create_app()
            uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info", log_config=None)
        else:
            from desktop.main import run_desktop

            run_desktop()
    except SystemExit:
        raise
    except BaseException as exc:
        _show_fatal_error(exc)
        raise


if __name__ == "__main__":
    main()
