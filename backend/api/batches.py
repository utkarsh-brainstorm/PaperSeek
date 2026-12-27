from __future__ import annotations

import shutil
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import FileResponse

from backend.core.config import settings
from backend.core.database import db_session, delete_batch_fts, utc_now
from backend.core.paths import ensure_batch_dirs, make_slug, safe_join
from backend.models.schemas import BatchCreate, BatchOut, BatchUpdate
from backend.services.import_service import resolve_data_path
from backend.services.sequence_service import format_seq_token

router = APIRouter(tags=["batches"])


def _row_to_batch(row) -> BatchOut:
    return BatchOut(
        id=row["id"],
        project_id=row["project_id"],
        name=row["name"],
        description=row["description"],
        folder_name=row["folder_name"],
        document_count=row["document_count"],
        page_count=row["page_count"],
        indexed_pages=row["indexed_pages"],
        queued_count=row["queued_count"],
        processing_count=row["processing_count"],
        completed_count=row["completed_count"],
        failed_count=row["failed_count"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


_BATCH_SELECT = """
SELECT
    b.*,
    (SELECT COUNT(*) FROM documents d WHERE d.batch_id = b.id) AS document_count,
    (SELECT COUNT(*) FROM pages p WHERE p.batch_id = b.id) AS page_count,
    (SELECT COUNT(*) FROM ocr_results o WHERE o.batch_id = b.id) AS indexed_pages,
    (SELECT COUNT(*) FROM documents d WHERE d.batch_id = b.id AND d.status IN ('IMPORTED', 'QUEUED')) AS queued_count,
    (SELECT COUNT(*) FROM documents d WHERE d.batch_id = b.id AND d.status IN ('PROCESSING', 'OCR_COMPLETED', 'INDEXED')) AS processing_count,
    (SELECT COUNT(*) FROM documents d WHERE d.batch_id = b.id AND d.status = 'COMPLETED') AS completed_count,
    (SELECT COUNT(*) FROM documents d WHERE d.batch_id = b.id AND d.status = 'FAILED') AS failed_count
FROM batches b
"""


@router.get("/api/batches/recent", response_model=list[dict])
def list_recent_batches(limit: int = 8) -> list[dict]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT
                b.id, b.project_id, b.name, b.updated_at,
                p.name AS project_name,
                (SELECT COUNT(*) FROM documents d WHERE d.batch_id = b.id) AS document_count,
                (SELECT COUNT(*) FROM pages pg WHERE pg.batch_id = b.id) AS page_count
            FROM batches b
            JOIN projects p ON p.id = b.project_id
            ORDER BY b.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]


@router.get("/api/projects/{project_id}/batches", response_model=list[BatchOut])
def list_project_batches(project_id: str) -> list[BatchOut]:
    with db_session() as conn:
        proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        rows = conn.execute(
            _BATCH_SELECT + " WHERE b.project_id = ? ORDER BY b.updated_at DESC, b.name ASC",
            (project_id,),
        ).fetchall()
        return [_row_to_batch(r) for r in rows]


@router.post("/api/projects/{project_id}/batches", response_model=BatchOut, status_code=201)
def create_batch(project_id: str, payload: BatchCreate) -> BatchOut:
    with db_session() as conn:
        proj = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

        name = payload.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Batch name cannot be empty")

        batch_id = str(uuid.uuid4())
        folder_name = make_slug(name, batch_id)
        now = utc_now()

        ensure_batch_dirs(proj["folder_name"], folder_name, settings)

        conn.execute(
            """
            INSERT INTO batches (id, project_id, name, description, folder_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (batch_id, project_id, name, payload.description.strip(), folder_name, now, now),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, project_id))

        row = conn.execute(_BATCH_SELECT + " WHERE b.id = ?", (batch_id,)).fetchone()
        return _row_to_batch(row)


@router.get("/api/batches/{batch_id}", response_model=BatchOut)
def get_batch(batch_id: str) -> BatchOut:
    with db_session() as conn:
        row = conn.execute(_BATCH_SELECT + " WHERE b.id = ?", (batch_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Batch not found")
        return _row_to_batch(row)


@router.patch("/api/batches/{batch_id}", response_model=BatchOut)
def update_batch(batch_id: str, payload: BatchUpdate) -> BatchOut:
    with db_session() as conn:
        existing = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Batch not found")

        new_name = payload.name.strip() if payload.name is not None else existing["name"]
        if not new_name:
            raise HTTPException(status_code=400, detail="Batch name cannot be empty")
        new_desc = payload.description.strip() if payload.description is not None else existing["description"]
        now = utc_now()

        conn.execute(
            "UPDATE batches SET name = ?, description = ?, updated_at = ? WHERE id = ?",
            (new_name, new_desc, now, batch_id),
        )
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (now, existing["project_id"]))
    return get_batch(batch_id)


@router.delete("/api/batches/{batch_id}")
def delete_batch(batch_id: str) -> dict:
    with db_session() as conn:
        existing = conn.execute(
            """
            SELECT b.*, p.folder_name AS project_folder
            FROM batches b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ?
            """,
            (batch_id,),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Batch not found")

        delete_batch_fts(conn, batch_id)
        conn.execute("DELETE FROM batches WHERE id = ?", (batch_id,))
        conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (utc_now(), existing["project_id"]))

        try:
            batch_dir = safe_join(
                settings.projects_dir, existing["project_folder"], existing["folder_name"]
            )
            if batch_dir.exists():
                trash_dest = settings.trash_dir / f"batch_{existing['folder_name']}"
                if trash_dest.exists():
                    shutil.rmtree(trash_dest, ignore_errors=True)
                shutil.move(str(batch_dir), str(trash_dest))
        except Exception:
            pass

    return {"deleted": True, "batch_id": batch_id}


@router.get("/api/batches/{batch_id}/download-images")
def download_batch_images(batch_id: str, background_tasks: BackgroundTasks):
    """Download all page images in this batch as an uncompressed ZIP ordered sequentially."""
    with db_session() as conn:
        batch = conn.execute(
            """
            SELECT b.id, b.name AS batch_name, p.name AS project_name
            FROM batches b
            JOIN projects p ON p.id = b.project_id
            WHERE b.id = ?
            """,
            (batch_id,),
        ).fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")

        rows = conn.execute(
            """
            SELECT pg.image_path, pg.page_number, pg.sequence_code, pg.doc_type,
                   d.original_filename
            FROM pages pg
            JOIN documents d ON d.id = pg.document_id
            WHERE pg.batch_id = ?
            ORDER BY CASE WHEN pg.sequence_number > 0 THEN 0 ELSE 1 END ASC,
                     pg.sequence_number ASC,
                     pg.page_number ASC
            """,
            (batch_id,),
        ).fetchall()

    exports_dir = settings.cache_dir / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    p_tok = format_seq_token(batch["project_name"], "Project", max_len=32)
    b_tok = format_seq_token(batch["batch_name"], "Batch", max_len=32)
    zip_name = f"{p_tok}_{b_tok}_images.zip"
    zip_path = exports_dir / f"{uuid.uuid4().hex}_{zip_name}"

    written = 0
    used_names: set[str] = set()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for idx, r in enumerate(rows, start=1):
            fp = resolve_data_path(r["image_path"], settings)
            if not fp.exists():
                continue
            doc_tok = format_seq_token(Path(r["original_filename"]).stem, "page", max_len=36)
            seq = (r["sequence_code"] or "").strip() or f"{idx:05d}"
            base_name = f"{seq}_{doc_tok}_p{r['page_number']:03d}{fp.suffix or '.jpg'}"
            arc_name = base_name
            if arc_name in used_names:
                arc_name = f"{seq}_{idx:04d}_{doc_tok}_p{r['page_number']:03d}{fp.suffix or '.jpg'}"
            used_names.add(arc_name)
            zf.write(fp, arcname=arc_name)
            written += 1

    if written == 0:
        zip_path.unlink(missing_ok=True)
        raise HTTPException(status_code=404, detail="No processed page images available in this batch")

    background_tasks.add_task(lambda p=zip_path: p.unlink(missing_ok=True))
    return FileResponse(path=str(zip_path), media_type="application/zip", filename=zip_name)
