# PaperSeek Architecture

## System Overview

```text
+---------------------------------------------------------------+
| Desktop Shell (pywebview + PyQt6-WebEngine)                   |
|   - Native window & OS file/folder dialog bridge              |
+------------------------------+--------------------------------+
                               | http://127.0.0.1:8765
+------------------------------v--------------------------------+
| Frontend (React + TypeScript + Vite + Tailwind CSS + Lucide)  |
|   - Global Visual Search (2-column page grid)                 |
|   - Project & Batch Explorer + Incremental Import             |
|   - Document Preview + Zoom + OCR Highlight & Correction      |
|   - Processing Queue & Settings / Backup                      |
+------------------------------+--------------------------------+
                               | REST API
+------------------------------v--------------------------------+
| Backend (FastAPI + Uvicorn on 127.0.0.1)                      |
|   - API Routers: projects, batches, documents, search, queue  |
|   - Background Worker: state machine + crash recovery         |
|   - Services:                                                 |
|       * pdf_service (PyMuPDF + Pillow page rendering)         |
|       * preprocessing (OpenCV deskew, CLAHE, quality metrics) |
|       * ocr_service (PaddleOCR 3.x + Tesseract fallback)      |
|       * entity_extraction (Hindi/English rules & classifier)  |
|       * matching (multi-signal candidate associations)        |
|       * search_engine (SQLite FTS5 + entity + RapidFuzz)      |
+------------------------------+--------------------------------+
                               |
+------------------------------v--------------------------------+
| Storage (Local Filesystem + SQLite WAL + FTS5)                |
|   data/                                                       |
|   ├── projects/<project>/<batch>/{documents,pages,thumbnails} |
|   ├── database/paperseek.db                                   |
|   ├── trash/                                                  |
|   └── backups/                                                |
+---------------------------------------------------------------+
```

## Key Design Decisions
1. **Strict Project & Batch Isolation**: Every `pages`, `ocr_results`, `entities`, and `pages_fts` row carries `project_id` and `batch_id`. All search queries filter explicitly on these scopes.
2. **Files on Disk, Metadata in SQLite**: Original files, rendered page PNGs, and WebP thumbnails stay on the filesystem; SQLite stores normalized metadata, OCR text, extracted entities, and the `pages_fts` FTS5 virtual table.
3. **Safe Deletion**: Deleting a document moves the managed original file to `data/trash/<doc_id>/`, removes rendered page/thumbnail derivatives, purges `pages_fts`, and deletes database rows atomically.
4. **Incremental Processing**: SHA-256 file hashing detects exact duplicates (skipped) and modified files (re-queued individually). Unmodified documents are never reprocessed.
