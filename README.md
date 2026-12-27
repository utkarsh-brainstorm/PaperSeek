# PaperSeek — Intelligent Local Document Search Engine

**Find documents, not files.**

PaperSeek is a local-first desktop document indexing and visual search application designed for digitizing and searching large collections of unstructured physical paperwork (admission forms, birth certificates, transfer certificates, marksheets, IDs, handwritten forms) in **Hindi, English, or mixed scripts**.

## Key Features
- **Local-First & Private**: Runs 100% offline on `127.0.0.1` with SQLite + FTS5. Zero telemetry, zero cloud dependencies, zero external API keys.
- **Projects & Batches**: Strictly isolated projects (e.g., *Student Records 2026*, *Employee Records*) with independent batches (`batch_001`, `batch_002`, etc.).
- **Incremental Processing**: Add, update, delete, or retry individual documents without ever reprocessing existing documents in a batch. SHA-256 duplicate detection prevents duplicate records.
- **Visual Two-Column Search Grid**: Instant hybrid search (FTS5 BM25 + exact phrase + entity boost + RapidFuzz OCR-error fuzzy matching) displaying large scannable page thumbnails with highlighted text snippets and match scores.
- **Document Preview & OCR Correction**: Full-resolution page viewer with zoom, page navigation, in-document OCR search (`Ctrl+F`), inline OCR correction (preserving original OCR output), entity extraction, candidate student document associations, and one-click **Open Original**.
- **Reliable Background Queue**: Crash-safe state machine (`IMPORTED -> QUEUED -> PROCESSING -> OCR_COMPLETED -> INDEXED -> COMPLETED`) with automatic startup recovery.

## Quick Start

```bash
# Launch desktop application
./paperseek.sh

# Or run local web server only
./paperseek.sh --headless --port 8765
```

See [docs/INSTALL.md](docs/INSTALL.md) for full setup, [docs/MODELS.md](docs/MODELS.md) for OCR model details, [docs/BACKUP.md](docs/BACKUP.md) for backup & recovery, and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for system architecture.
