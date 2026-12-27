# Installation Guide (Linux)

## 1. System Prerequisites
- Python 3.11 or 3.12 (recommended for PaddleOCR 3.x compatibility)
- Node.js 20+ and npm (for building the frontend bundle)
- Tesseract OCR with English & Hindi language packs (optional fallback engine):
  ```bash
  sudo apt update
  sudo apt install -y tesseract-ocr tesseract-ocr-eng tesseract-ocr-hin
  ```

## 2. Backend & Desktop Environment
Using `uv` (recommended) or `python3 -m venv`:
```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python \
  fastapi "uvicorn[standard]" python-multipart pymupdf pillow \
  opencv-contrib-python rapidfuzz pytest httpx psutil pydantic \
  paddlepaddle paddleocr pytesseract "pywebview[qt]" qtpy PyQt6 PyQt6-WebEngine
```

### Optional NVIDIA GPU Acceleration (CUDA 12.x / GTX 1650+)
To enable NVIDIA GPU acceleration (replace `paddlepaddle` CPU with `paddlepaddle-gpu`):
```bash
uv pip uninstall --python .venv/bin/python paddlepaddle
uv pip install --python .venv/bin/python paddlepaddle-gpu==3.3.0 \
  --index-url https://www.paddlepaddle.org.cn/packages/stable/cu126/ \
  --extra-index-url https://pypi.org/simple --index-strategy unsafe-best-match
```
PaperSeek automatically detects **Dedicated GPU**, **Integrated GPU**, and **CPU-only** modes (configurable in **Settings -> Hardware Acceleration Mode**).

## 3. Build Frontend
```bash
cd frontend
npm install
npm run build
cd ..
```

## 4. Install Linux Desktop Entry
```bash
./scripts/install_desktop.sh
```
This installs `paperseek.desktop` into `~/.local/share/applications/` so PaperSeek appears in your application launcher.

## 5. Run PaperSeek
```bash
./paperseek.sh
```
