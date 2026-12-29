from __future__ import annotations

import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any
import uuid

# Ensure project root is on sys.path
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import uvicorn
import webview

from backend.core.config import settings
from backend.main import create_app


def _find_free_port(preferred: int = 8765) -> int:
    for port in [preferred, *range(preferred + 1, preferred + 50)]:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_server(url: str, timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


class DesktopBridge:
    """JS-accessible pywebview bridge for native OS file/folder pickers and multi-window launching."""

    _window_creator: Any = None

    def __init__(self) -> None:
        self._window: webview.Window | None = None

    @classmethod
    def set_window_creator(cls, fn: Any) -> None:
        cls._window_creator = fn

    def attach(self, window: webview.Window) -> None:
        self._window = window

    def open_new_window(self, win_id: str = "", title: str = "PaperSeek", initial_view: str = "") -> bool:
        if callable(self._window_creator):
            self._window_creator(win_id, title, initial_view)
            return True
        return False

    def pick_files(self) -> list[str]:
        if not self._window:
            return []
        result = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=True,
            file_types=(
                "Documents & Bundles (*.pdf;*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.webp;*.zip)",
                "All files (*.*)",
            ),
        )
        return list(result) if result else []

    def pick_folder(self) -> list[str]:
        if not self._window:
            return []
        result = self._window.create_file_dialog(
            webview.FileDialog.FOLDER,
            allow_multiple=False,
        )
        return list(result) if result else []

    def pick_snapshot_zip(self) -> list[str]:
        if not self._window:
            return []
        result = self._window.create_file_dialog(
            webview.FileDialog.OPEN,
            allow_multiple=False,
            file_types=("PaperSeek Snapshots (*.zip)", "All files (*.*)"),
        )
        return list(result) if result else []


def run_desktop() -> None:
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    port = _find_free_port(settings.port)
    settings.port = port

    app = create_app()
    server_config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        log_config=None,
    )
    server = uvicorn.Server(server_config)
    server_thread = threading.Thread(target=server.run, daemon=True, name="PaperSeekServer")
    server_thread.start()

    base_url = f"http://127.0.0.1:{port}"
    if not _wait_for_server(f"{base_url}/api/health", timeout=35.0):
        print("ERROR: PaperSeek backend failed to start in time.", file=sys.stderr, flush=True)
        server.should_exit = True
        raise RuntimeError(f"PaperSeek local server did not respond at {base_url}/api/health")

    webview.settings["ALLOW_DOWNLOADS"] = True
    webview_storage = settings.cache_dir / "webview"
    webview_storage.mkdir(parents=True, exist_ok=True)

    _active_windows: set[webview.Window] = set()

    def _register_window(win: webview.Window, win_bridge: DesktopBridge) -> None:
        _active_windows.add(win)
        win_bridge.attach(win)

        def _on_closed() -> None:
            _active_windows.discard(win)
            if len(_active_windows) == 0:
                server.should_exit = True

        win.events.closed += _on_closed

    def _create_secondary_window(win_id: str = "", title: str = "PaperSeek", initial_view: str = "") -> None:
        wid = (win_id or str(uuid.uuid4())[:8]).strip()
        qs = f"?window_id={wid}"
        if initial_view:
            qs += f"&view={initial_view}"
        sub_bridge = DesktopBridge()
        sub_win = webview.create_window(
            title=title or f"PaperSeek — Window {wid}",
            url=f"{base_url}/{qs}",
            width=1280,
            height=840,
            min_size=(920, 600),
            text_select=True,
            js_api=sub_bridge,
        )
        _register_window(sub_win, sub_bridge)

    DesktopBridge.set_window_creator(_create_secondary_window)

    bridge = DesktopBridge()
    window = webview.create_window(
        title="PaperSeek — Intelligent Local Document Search",
        url=f"{base_url}/?window_id=main",
        width=1360,
        height=880,
        min_size=(960, 640),
        text_select=True,
        js_api=bridge,
    )
    _register_window(window, bridge)

    def _apply_qt_hooks() -> None:
        icon_path = settings.root_dir / "desktop" / "assets" / "paperseek_256.png"
        try:
            from PyQt6.QtCore import QMetaObject, QObject, Qt, pyqtSlot
            from PyQt6.QtGui import QIcon
            from PyQt6.QtWebEngineCore import QWebEngineProfile
            from PyQt6.QtWidgets import QApplication, QFileDialog

            app_inst = QApplication.instance()
            if app_inst is None:
                return

            class _QtMainSetup(QObject):
                @pyqtSlot()
                def apply(self) -> None:
                    if icon_path.exists():
                        app_inst.setWindowIcon(QIcon(str(icon_path)))

                    profile = QWebEngineProfile.defaultProfile()

                    def _on_download_requested(download) -> None:
                        suggested = download.downloadFileName() or "paperseek_export.zip"
                        default_dir = Path.home() / "Downloads"
                        default_dir.mkdir(parents=True, exist_ok=True)
                        target_path, _ = QFileDialog.getSaveFileName(
                            None,
                            "Save PaperSeek Export",
                            str(default_dir / suggested),
                        )
                        if not target_path:
                            download.cancel()
                            return
                        chosen = Path(target_path)
                        download.setDownloadDirectory(str(chosen.parent))
                        download.setDownloadFileName(chosen.name)
                        download.accept()

                    self._dl_cb = _on_download_requested
                    profile.downloadRequested.connect(self._dl_cb)

            helper = _QtMainSetup()
            helper.moveToThread(app_inst.thread())
            # Keep reference alive for the lifetime of QApplication
            app_inst._paperseek_qt_helper = helper  # type: ignore[attr-defined]
            QMetaObject.invokeMethod(helper, "apply", Qt.ConnectionType.QueuedConnection)
        except Exception as exc:
            print(f"WARNING: Qt window hook setup failed: {exc}", file=sys.stderr, flush=True)

    try:
        if sys.platform == "win32":
            # Prefer native Edge WebView2 on Windows; avoid PyInstaller QtWebEngine subprocess issues.
            try:
                webview.start(
                    gui="edgechromium",
                    private_mode=False,
                    storage_path=str(webview_storage),
                )
            except Exception as edge_exc:
                print(
                    f"WARNING: Edge WebView2 startup failed ({edge_exc}); falling back to Qt.",
                    file=sys.stderr,
                    flush=True,
                )
                os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
                os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--no-sandbox --disable-gpu-sandbox")
                webview.start(
                    _apply_qt_hooks,
                    gui="qt",
                    private_mode=False,
                    storage_path=str(webview_storage),
                )
        else:
            try:
                webview.start(
                    _apply_qt_hooks,
                    gui="qt",
                    private_mode=False,
                    storage_path=str(webview_storage),
                )
            except Exception as qt_exc:
                print(
                    f"WARNING: Qt startup failed ({qt_exc}); falling back to default pywebview backend.",
                    file=sys.stderr,
                    flush=True,
                )
                webview.start(private_mode=False, storage_path=str(webview_storage))
    finally:
        server.should_exit = True
        server_thread.join(timeout=3.0)


if __name__ == "__main__":
    run_desktop()
