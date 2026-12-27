from __future__ import annotations

import json
import shutil
import sqlite3
import uuid
from pathlib import Path

from backend.core.config import Settings, settings as default_settings
from backend.core.database import delete_document_fts, utc_now
from backend.core.paths import ensure_batch_dirs, safe_join, sanitize_filename
from backend.models.schemas import ImportFileResult
from backend.services.pdf_service import (
    compute_file_hash,
    detect_mime_type,
    validate_document_file,
)
from backend.services.sequence_service import (
    extract_source_timestamp,
    normalize_iso_utc,
)


def _rel_path(path: Path, cfg: Settings) -> str:
    return path.resolve().relative_to(cfg.data_dir.resolve()).as_posix()


def resolve_data_path(rel_path: str, cfg: Settings = default_settings) -> Path:
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    return safe_join(cfg.data_dir, *parts)


def import_local_file_to_batch(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    batch_id: str,
    source_path: Path,
    original_filename: str | None = None,
    source_timestamp: str | None = None,
    cfg: Settings = default_settings,
) -> ImportFileResult:
    display_name = sanitize_filename(original_filename or source_path.name)
    valid, reason = validate_document_file(source_path)
    if not valid:
        return ImportFileResult(
            filename=display_name,
            status="error",
            message=reason,
        )

    batch_row = conn.execute(
        """
        SELECT b.id, b.folder_name AS batch_folder, p.folder_name AS project_folder
        FROM batches b
        JOIN projects p ON p.id = b.project_id
        WHERE b.id = ? AND b.project_id = ?
        """,
        (batch_id, project_id),
    ).fetchone()
    if not batch_row:
        return ImportFileResult(
            filename=display_name,
            status="error",
            message="Target project or batch not found",
        )

    file_hash = compute_file_hash(source_path)
    file_size = source_path.stat().st_size
    file_ext = source_path.suffix.lower()
    mime_type = detect_mime_type(source_path)
    now = utc_now()
    source_ts = (
        normalize_iso_utc(source_timestamp)
        if source_timestamp
        else extract_source_timestamp(source_path, fallback_iso=now)
    )

    # Check exact hash duplicate within this batch
    existing_same_hash = conn.execute(
        """
        SELECT id, status FROM documents
        WHERE batch_id = ? AND file_hash = ?
        """,
        (batch_id, file_hash),
    ).fetchone()
    if existing_same_hash:
        doc_id = existing_same_hash["id"]
        if existing_same_hash["status"] in ("FAILED", "CANCELLED"):
            requeue_document(conn, doc_id)
            return ImportFileResult(
                filename=display_name,
                status="updated",
                document_id=doc_id,
                message="Previously failed document re-queued for processing",
            )
        return ImportFileResult(
            filename=display_name,
            status="duplicate",
            document_id=doc_id,
            message="Identical file already exists in this batch",
        )

    dirs = ensure_batch_dirs(batch_row["project_folder"], batch_row["batch_folder"], cfg)
    docs_dir = dirs["documents"]

    # Check if filename exists with a different hash -> changed source file
    existing_same_name = conn.execute(
        """
        SELECT id, file_path FROM documents
        WHERE batch_id = ? AND original_filename = ?
        """,
        (batch_id, display_name),
    ).fetchone()

    if existing_same_name:
        doc_id = existing_same_name["id"]
        # Archive previous version to trash and replace managed file
        old_file = resolve_data_path(existing_same_name["file_path"], cfg)
        if old_file.exists():
            trash_target = cfg.trash_dir / f"{doc_id}_prev_{old_file.name}"
            trash_target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old_file), str(trash_target))

        stored_name = f"{Path(display_name).stem}_{doc_id[:8]}{file_ext}"
        dest_path = safe_join(docs_dir, stored_name)
        shutil.copy2(str(source_path), str(dest_path))

        # Clear old pages/FTS/entities for incremental re-indexing of this changed doc
        _cleanup_document_generated_files(conn, doc_id, cfg)
        delete_document_fts(conn, doc_id)
        conn.execute("DELETE FROM entities WHERE document_id = ?", (doc_id,))
        conn.execute("DELETE FROM pages WHERE document_id = ?", (doc_id,))
        conn.execute("DELETE FROM document_associations WHERE document_a_id = ? OR document_b_id = ?", (doc_id, doc_id))

        conn.execute(
            """
            UPDATE documents
            SET stored_filename = ?, file_path = ?, file_ext = ?, mime_type = ?,
                file_size = ?, file_hash = ?, page_count = 0, status = 'QUEUED',
                error_message = '', needs_review = 0, quality_flags = '[]',
                source_timestamp = ?, sequence_number = 0, sequence_code = '',
                processed_at = '', updated_at = ?
            WHERE id = ?
            """,
            (
                stored_name,
                _rel_path(dest_path, cfg),
                file_ext,
                mime_type,
                file_size,
                file_hash,
                source_ts,
                now,
                doc_id,
            ),
        )
        _create_or_reset_job(conn, doc_id, project_id, batch_id, now)
        conn.execute("UPDATE batches SET updated_at = ? WHERE id = ?", (now, batch_id))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))
        return ImportFileResult(
            filename=display_name,
            status="updated",
            document_id=doc_id,
            message="Modified file detected; queued for incremental reprocessing",
        )

    # New document import
    doc_id = str(uuid.uuid4())
    stored_name = f"{Path(display_name).stem}_{doc_id[:8]}{file_ext}"
    dest_path = safe_join(docs_dir, stored_name)
    shutil.copy2(str(source_path), str(dest_path))

    conn.execute(
        """
        INSERT INTO documents (
            id, project_id, batch_id, original_filename, stored_filename,
            file_path, file_ext, mime_type, file_size, file_hash,
            page_count, doc_type, doc_type_confidence, status, error_message,
            needs_review, quality_flags, source_timestamp, sequence_number, sequence_code,
            imported_at, processed_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'other', 0.0, 'IMPORTED', '', 0, '[]', ?, 0, '', ?, '', ?)
        """,
        (
            doc_id,
            project_id,
            batch_id,
            display_name,
            stored_name,
            _rel_path(dest_path, cfg),
            file_ext,
            mime_type,
            file_size,
            file_hash,
            source_ts,
            now,
            now,
        ),
    )

    _create_or_reset_job(conn, doc_id, project_id, batch_id, now)
    conn.execute("UPDATE documents SET status = 'QUEUED', updated_at = ? WHERE id = ?", (now, doc_id))
    conn.execute("UPDATE batches SET updated_at = ? WHERE id = ?", (now, batch_id))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

    return ImportFileResult(
        filename=display_name,
        status="imported",
        document_id=doc_id,
        message="Imported and queued for OCR",
    )


def _create_or_reset_job(
    conn: sqlite3.Connection,
    document_id: str,
    project_id: str,
    batch_id: str,
    now: str,
) -> str:
    # Cancel any existing active/old jobs for this document
    conn.execute(
        "DELETE FROM processing_jobs WHERE document_id = ?",
        (document_id,),
    )
    job_id = str(uuid.uuid4())
    logs = [{"ts": now, "event": "QUEUED", "detail": "Job queued for processing"}]
    conn.execute(
        """
        INSERT INTO processing_jobs (
            id, document_id, project_id, batch_id, status,
            current_page, total_pages, attempts, error_message, log_lines,
            created_at, started_at, finished_at, updated_at
        ) VALUES (?, ?, ?, ?, 'QUEUED', 0, 0, 0, '', ?, ?, '', '', ?)
        """,
        (job_id, document_id, project_id, batch_id, json.dumps(logs), now, now),
    )
    return job_id


def requeue_document(conn: sqlite3.Connection, document_id: str) -> bool:
    doc = conn.execute(
        "SELECT id, project_id, batch_id FROM documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    if not doc:
        return False
    now = utc_now()
    conn.execute(
        "UPDATE documents SET status = 'QUEUED', error_message = '', updated_at = ? WHERE id = ?",
        (now, document_id),
    )
    _create_or_reset_job(conn, document_id, doc["project_id"], doc["batch_id"], now)
    return True


def _cleanup_document_generated_files(
    conn: sqlite3.Connection,
    document_id: str,
    cfg: Settings = default_settings,
) -> None:
    pages = conn.execute(
        "SELECT image_path, thumbnail_path FROM pages WHERE document_id = ?",
        (document_id,),
    ).fetchall()
    for p in pages:
        for col in ("image_path", "thumbnail_path"):
            rel = p[col]
            if rel:
                try:
                    fp = resolve_data_path(rel, cfg)
                    if fp.exists() and fp.is_file():
                        fp.unlink()
                except Exception:
                    pass


def safe_delete_document(
    conn: sqlite3.Connection,
    document_id: str,
    cfg: Settings = default_settings,
) -> bool:
    doc = conn.execute(
        "SELECT id, file_path, stored_filename, batch_id, project_id FROM documents WHERE id = ?",
        (document_id,),
    ).fetchone()
    if not doc:
        return False

    # Move original file to application trash area before DB removal
    if doc["file_path"]:
        try:
            src_file = resolve_data_path(doc["file_path"], cfg)
            if src_file.exists() and src_file.is_file():
                trash_subdir = cfg.trash_dir / doc["id"]
                trash_subdir.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src_file), str(trash_subdir / src_file.name))
        except Exception:
            pass

    _cleanup_document_generated_files(conn, document_id, cfg)
    delete_document_fts(conn, document_id)
    conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))
    now = utc_now()
    conn.execute("UPDATE batches SET updated_at = ? WHERE id = ?", (now, doc["batch_id"]))
    conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, doc["project_id"]))
    return True
