# OCR Models & Offline Setup

PaperSeek uses **PaddleOCR 3.x** as its primary OCR engine and **Tesseract 5.x** (`eng+hin`) as an automatic fallback.

## PaddleOCR 3.x Models
On first run (or during model pre-warming), PaddleOCR downloads and caches official models locally under `~/.paddlex/official_models/`:
- Text detection: `PP-OCRv5_mobile_det` / `PP-OCRv5_server_det`
- Devanagari (Hindi + English/Digits) recognition: `devanagari_PP-OCRv5_mobile_rec`
- English recognition (when English-only mode is selected): `en_PP-OCRv5_mobile_rec`

To pre-download models so PaperSeek works 100% offline in air-gapped environments:
```bash
.venv/bin/python -c "
from paddleocr import PaddleOCR
PaddleOCR(
    text_detection_model_name='PP-OCRv5_mobile_det',
    text_recognition_model_name='devanagari_PP-OCRv5_mobile_rec',
    use_doc_orientation_classify=False,
    use_doc_unwarping=False,
    use_textline_orientation=False,
    enable_mkldnn=False,
)
"
```

## Handwriting & Difficult Scans
- Printed Hindi, printed English, and mixed Hindi-English forms work reliably with PaddleOCR `lang='hi'` + OpenCV preprocessing (deskew + CLAHE contrast enhancement).
- Cursive or heavily degraded handwriting may have lower recognition confidence. Pages with low confidence (`< 55%`) or blur are automatically flagged **Needs Review** so staff can inspect the scanned image and optionally correct the OCR text inline in the Document Preview modal.
- For difficult handwriting, an optional **local Vision-Language Model** pathway (e.g., an offline Ollama instance running on `127.0.0.1:11434`) can be enabled in Settings without blocking normal OCR processing when unavailable.
