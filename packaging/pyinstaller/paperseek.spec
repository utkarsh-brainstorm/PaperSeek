# -*- mode: python ; coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).resolve().parent.parent

datas = [
    (str(ROOT / "frontend" / "dist"), "frontend/dist"),
    (str(ROOT / "desktop" / "assets"), "desktop/assets"),
]
binaries = []

# Include PaddleOCR & PaddleX YAML pipeline configs (WITHOUT pre-bundled heavy weights)
for pkg in ("paddlex", "paddleocr"):
    try:
        datas += collect_data_files(pkg, excludes=["**/tests/**", "**/__pycache__/**"])
    except Exception:
        pass

# Include pythonnet / clr_loader runtime assets for Windows Edge WebView2
for pkg in ("clr_loader", "webview"):
    try:
        datas += collect_data_files(pkg)
    except Exception:
        pass
    try:
        binaries += collect_dynamic_libs(pkg)
    except Exception:
        pass

hiddenimports = [
    "backend.main",
    "backend.services.ocr_worker_proc",
    "backend.services.model_manager",
    "backend.services.snapshot_service",
    "backend.services.sequence_service",
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "webview",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
    "webview.platforms.qt",
    "clr",
    "clr_loader",
    "pythonnet",
    "PyQt6",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.QtWebEngineCore",
    "paddleocr",
    "pytesseract",
    "pymupdf",
    "fitz",
    "cv2",
    "PIL",
    "rapidfuzz",
    "psutil",
    "httpx",
]

for pkg in ("backend", "desktop", "paddleocr", "clr_loader"):
    try:
        hiddenimports += collect_submodules(pkg, on_error="ignore")
    except Exception:
        pass

try:
    hiddenimports += collect_submodules(
        "paddlex",
        filter=lambda name: "genai" not in name and "serving" not in name and "tests" not in name,
        on_error="ignore",
    )
except Exception:
    pass

icon_file = ROOT / "desktop" / "assets" / "paperseek.ico"

a = Analysis(
    [str(ROOT / "desktop" / "launcher.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=list(dict.fromkeys(hiddenimports)),
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "pytest", "IPython", "jupyter", "paddlex.inference.genai"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PaperSeek",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(icon_file) if icon_file.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="PaperSeek",
)
