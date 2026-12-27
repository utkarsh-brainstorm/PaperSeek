from __future__ import annotations

import argparse
import multiprocessing
import os
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _ensure_std_streams() -> None:
    """Windows PyInstaller GUI builds (console=False) set sys.stdout/stderr to None; redirect safely."""
    import io

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8", errors="replace") if os.path.exists(os.devnull) else io.StringIO()
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8", errors="replace") if os.path.exists(os.devnull) else io.StringIO()


def main() -> None:
    multiprocessing.freeze_support()
    _ensure_std_streams()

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


if __name__ == "__main__":
    main()
