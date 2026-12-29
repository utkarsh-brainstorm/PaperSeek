#!/usr/bin/env python3
"""
Standalone ingestion script: reads structured JSON output produced by the
Experimental Structured Data Extraction Model (Aadhar & Samagra) and inserts
records into PaperSeek's SQLite tables (`extracted_aadhar_records`,
`extracted_samagra_members`).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.core.config import settings
from backend.core.database import db_session, init_db
from backend.services.structured_db_inserter import ingest_structured_json_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingest structured Aadhar/Samagra JSON into PaperSeek SQLite DB")
    parser.add_argument("json_file", type=Path, help="Path to structured extraction JSON output file")
    parser.add_argument("--data-dir", type=Path, default=None, help="Optional PaperSeek data dir override")
    args = parser.parse_args()

    if args.data_dir:
        settings.data_dir = args.data_dir.expanduser().resolve()

    init_db(cfg=settings)
    with db_session(cfg=settings) as conn:
        stats = ingest_structured_json_file(conn, args.json_file)
    print(f"Ingestion complete: {stats}")


if __name__ == "__main__":
    main()
