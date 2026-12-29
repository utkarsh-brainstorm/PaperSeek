from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from backend.core.config import settings
from backend.core.database import db_session, upsert_page_fts, utc_now
from backend.core.paths import IMPORTABLE_EXTENSIONS, SUPPORTED_EXTENSIONS, sanitize_filename
from backend.models.schemas import (
    DocumentDetailOut,
    DocumentOut,
    EntityOut,
    ImportFileResult,
    ImportPathsRequest,
    ImportResponse,
    OcrCorrectionRequest,
    PageDetailOut,
)
from backend.services.bundle_import import import_bundle_zip_to_batch
from backend.services.entity_extraction import classify_document, extract_entities, normalize_text
from backend.services.import_service import (
    import_local_file_to_batch,
    requeue_document,
    resolve_data_path,
    safe_delete_document,
)
from backend.services.matching import compute_document_associations
from backend.services.pdf_service import detect_mime_type
from backend.services.sequence_service import extract_source_timestamp, format_seq_token

router = APIRouter(tags=["documents"])


def _wake_worker(request: Request) -> None:
    worker = getattr(request.app.state, "worker", None)
    if worker is not None:
        worker.notify()


def _row_to_doc(row) -> DocumentOut:
    try:
        q_flags = json.loads(row["quality_flags"] or "[]")
    except Exception:
        q_flags = []
    first_pid = row["first_page_id"] if "first_page_id" in row.keys() else None
    keys = set(row.keys())
    return DocumentOut(
        id=row["id"],
        project_id=row["project_id"],
        batch_id=row["batch_id"],
        original_filename=row["original_filename"],
        file_ext=row["file_ext"],
        file_size=row["file_size"],
        file_hash=row["file_hash"],
        page_count=row["page_count"],
        doc_type=row["doc_type"],
        doc_type_confidence=row["doc_type_confidence"],
        experimental_doc_type=row["experimental_doc_type"] if "experimental_doc_type" in keys else "",
        experimental_confidence=float(row["experimental_confidence"] or 0.0) if "experimental_confidence" in keys else 0.0,
        doc_type_locked=bool(row["doc_type_locked"]) if "doc_type_locked" in keys else False,
        doc_type_source=str(row["doc_type_source"] or "auto") if "doc_type_source" in keys else "auto",
        status=row["status"],
        error_message=row["error_message"],
        needs_review=bool(row["needs_review"]),
        quality_flags=q_flags,
        source_timestamp=row["source_timestamp"] if "source_timestamp" in keys else "",
        sequence_number=int(row["sequence_number"] or 0) if "sequence_number" in keys else 0,
        sequence_code=row["sequence_code"] if "sequence_code" in keys else "",
        imported_at=row["imported_at"],
        processed_at=row["processed_at"],
        updated_at=row["updated_at"],
        first_page_id=first_pid,
        first_thumbnail_url=f"/api/pages/{first_pid}/thumbnail" if first_pid else None,
    )


@router.get("/api/batches/{batch_id}/documents", response_model=list[DocumentOut])
def list_batch_documents(
    batch_id: str,
    status: str | None = Query(default=None),
    doc_type: str | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> list[DocumentOut]:
    with db_session() as conn:
        batch = conn.execute("SELECT id FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")

        clauses = ["d.batch_id = ?"]
        params: list[Any] = [batch_id]
        if status and status != "all":
            if status == "needs_review":
                clauses.append("d.needs_review = 1")
            else:
                clauses.append("d.status = ?")
                params.append(status)
        if doc_type and doc_type != "all":
            clauses.append("d.doc_type = ?")
            params.append(doc_type)

        sql = f"""
            SELECT
                d.*,
                (SELECT p.id FROM pages p WHERE p.document_id = d.id ORDER BY p.page_number ASC LIMIT 1) AS first_page_id
            FROM documents d
            WHERE {" AND ".join(clauses)}
            ORDER BY CASE WHEN d.sequence_number > 0 THEN 0 ELSE 1 END ASC,
                     d.sequence_number ASC,
                     COALESCE(NULLIF(d.source_timestamp, ''), d.imported_at) ASC,
                     d.imported_at ASC
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])
        rows = conn.execute(sql, params).fetchall()
        return [_row_to_doc(r) for r in rows]


@router.post("/api/batches/{batch_id}/import", response_model=ImportResponse)
async def import_documents_upload(
    batch_id: str,
    request: Request,
    files: list[UploadFile] = File(...),
) -> ImportResponse:
    with db_session() as conn:
        batch = conn.execute("SELECT id, project_id FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        project_id = batch["project_id"]

    upload_tmp_dir = settings.cache_dir / "uploads" / str(uuid.uuid4())
    upload_tmp_dir.mkdir(parents=True, exist_ok=True)
    results: list[ImportFileResult] = []

    try:
        staged_files: list[tuple[int, str, Path]] = []
        zip_files: list[tuple[str, Path]] = []
        for idx, up in enumerate(files):
            orig_name = sanitize_filename(up.filename or "upload")
            tmp_path = upload_tmp_dir / f"{uuid.uuid4().hex}_{orig_name}"
            try:
                with tmp_path.open("wb") as out_f:
                    while chunk := await up.read(65536):
                        out_f.write(chunk)
                if tmp_path.suffix.lower() == ".zip":
                    zip_files.append((orig_name, tmp_path))
                else:
                    # Slight offset preserves user selection order if file lacks EXIF/PDF date
                    base_mtime = tmp_path.stat().st_mtime + (idx * 0.001)
                    os.utime(tmp_path, (base_mtime, base_mtime))
                    staged_files.append((idx, orig_name, tmp_path))
            except Exception as exc:
                results.append(
                    ImportFileResult(filename=orig_name, status="error", message=str(exc))
                )

        # Sort non-zip uploads chronologically by EXIF capture / PDF modified / mtime
        stamped_files = [
            (extract_source_timestamp(tmp_path), idx, orig_name, tmp_path)
            for idx, orig_name, tmp_path in staged_files
        ]
        stamped_files.sort(key=lambda item: (item[0], item[1]))

        with db_session() as conn:
            for orig_name, zip_tmp in zip_files:
                try:
                    results.extend(
                        import_bundle_zip_to_batch(
                            conn,
                            project_id=project_id,
                            batch_id=batch_id,
                            zip_path=zip_tmp,
                            cfg=settings,
                        )
                    )
                except Exception as exc:
                    results.append(
                        ImportFileResult(filename=orig_name, status="error", message=str(exc))
                    )
                finally:
                    zip_tmp.unlink(missing_ok=True)

            for sort_ts, _idx, orig_name, tmp_path in stamped_files:
                try:
                    res = import_local_file_to_batch(
                        conn,
                        project_id=project_id,
                        batch_id=batch_id,
                        source_path=tmp_path,
                        original_filename=orig_name,
                        source_timestamp=sort_ts,
                        cfg=settings,
                    )
                    results.append(res)
                except Exception as exc:
                    results.append(
                        ImportFileResult(filename=orig_name, status="error", message=str(exc))
                    )
                finally:
                    tmp_path.unlink(missing_ok=True)
    finally:
        shutil.rmtree(upload_tmp_dir, ignore_errors=True)

    _wake_worker(request)
    return ImportResponse(
        batch_id=batch_id,
        imported_count=sum(1 for r in results if r.status in ("imported", "updated")),
        duplicate_count=sum(1 for r in results if r.status == "duplicate"),
        error_count=sum(1 for r in results if r.status == "error"),
        results=results,
    )


@router.post("/api/batches/{batch_id}/import-paths", response_model=ImportResponse)
def import_documents_from_paths(
    batch_id: str,
    payload: ImportPathsRequest,
    request: Request,
) -> ImportResponse:
    with db_session() as conn:
        batch = conn.execute("SELECT id, project_id FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if not batch:
            raise HTTPException(status_code=404, detail="Batch not found")
        project_id = batch["project_id"]

        expanded_files: list[Path] = []
        for raw_p in payload.paths:
            p = Path(raw_p).expanduser()
            if not p.exists():
                continue
            if p.is_dir():
                for child in sorted(p.rglob("*")):
                    if child.is_file() and child.suffix.lower() in IMPORTABLE_EXTENSIONS:
                        expanded_files.append(child)
            elif p.is_file():
                expanded_files.append(p)

        results: list[ImportFileResult] = []
        zip_paths = [fp for fp in expanded_files if fp.suffix.lower() == ".zip"]
        doc_paths = [fp for fp in expanded_files if fp.suffix.lower() != ".zip"]
        stamped_docs = [
            (extract_source_timestamp(fp), idx, fp)
            for idx, fp in enumerate(doc_paths)
        ]
        stamped_docs.sort(key=lambda item: (item[0], item[2].name, item[1]))

        for zip_fp in zip_paths:
            results.extend(
                import_bundle_zip_to_batch(
                    conn,
                    project_id=project_id,
                    batch_id=batch_id,
                    zip_path=zip_fp,
                    cfg=settings,
                )
            )
        for sort_ts, _idx, file_path in stamped_docs:
            res = import_local_file_to_batch(
                conn,
                project_id=project_id,
                batch_id=batch_id,
                source_path=file_path,
                original_filename=file_path.name,
                source_timestamp=sort_ts,
                cfg=settings,
            )
            results.append(res)

    _wake_worker(request)
    return ImportResponse(
        batch_id=batch_id,
        imported_count=sum(1 for r in results if r.status in ("imported", "updated")),
        duplicate_count=sum(1 for r in results if r.status == "duplicate"),
        error_count=sum(1 for r in results if r.status == "error"),
        results=results,
    )


@router.get("/api/documents/{document_id}", response_model=DocumentDetailOut)
def get_document_detail(document_id: str) -> DocumentDetailOut:
    with db_session() as conn:
        doc_row = conn.execute(
            """
            SELECT
                d.*,
                p.name AS project_name,
                b.name AS batch_name,
                (SELECT pg.id FROM pages pg WHERE pg.document_id = d.id ORDER BY pg.page_number ASC LIMIT 1) AS first_page_id
            FROM documents d
            JOIN projects p ON p.id = d.project_id
            JOIN batches b ON b.id = d.batch_id
            WHERE d.id = ?
            """,
            (document_id,),
        ).fetchone()
        if not doc_row:
            raise HTTPException(status_code=404, detail="Document not found")

        ent_rows = conn.execute(
            "SELECT * FROM entities WHERE document_id = ? ORDER BY confidence DESC",
            (document_id,),
        ).fetchall()
        entities_by_page: dict[str, list[EntityOut]] = {}
        all_entities: list[EntityOut] = []
        for er in ent_rows:
            ent = EntityOut(
                id=er["id"],
                document_id=er["document_id"],
                page_id=er["page_id"],
                field_name=er["field_name"],
                original_value=er["original_value"],
                normalized_value=er["normalized_value"],
                source_text=er["source_text"],
                confidence=er["confidence"],
                verified=bool(er["verified"]),
            )
            all_entities.append(ent)
            entities_by_page.setdefault(er["page_id"], []).append(ent)

        page_rows = conn.execute(
            """
            SELECT
                pg.*,
                COALESCE(o.original_text, '') AS original_text,
                o.corrected_text AS corrected_text,
                COALESCE(o.effective_text, '') AS effective_text,
                COALESCE(o.engine_name, '') AS engine_name,
                COALESCE(o.engine_version, '') AS engine_version,
                COALESCE(o.language_detected, '') AS language_detected,
                COALESCE(o.avg_confidence, 0.0) AS avg_confidence,
                COALESCE(o.regions_json, '[]') AS regions_json,
                COALESCE(o.processed_at, '') AS ocr_processed_at
            FROM pages pg
            LEFT JOIN ocr_results o ON o.page_id = pg.id
            WHERE pg.document_id = ?
            ORDER BY pg.page_number ASC
            """,
            (document_id,),
        ).fetchall()

        pages: list[PageDetailOut] = []
        for pr in page_rows:
            try:
                q_flags = json.loads(pr["quality_flags"] or "[]")
            except Exception:
                q_flags = []
            try:
                regions = json.loads(pr["regions_json"] or "[]")
            except Exception:
                regions = []
            p_keys = set(pr.keys())
            pages.append(
                PageDetailOut(
                    id=pr["id"],
                    document_id=pr["document_id"],
                    project_id=pr["project_id"],
                    batch_id=pr["batch_id"],
                    page_number=pr["page_number"],
                    source_timestamp=pr["source_timestamp"] if "source_timestamp" in p_keys else "",
                    sequence_number=int(pr["sequence_number"] or 0) if "sequence_number" in p_keys else 0,
                    sequence_code=pr["sequence_code"] if "sequence_code" in p_keys else "",
                    width=pr["width"],
                    height=pr["height"],
                    blur_score=pr["blur_score"],
                    brightness_score=pr["brightness_score"],
                    quality_flags=q_flags,
                    ocr_status=pr["ocr_status"],
                    image_url=f"/api/pages/{pr['id']}/image",
                    thumbnail_url=f"/api/pages/{pr['id']}/thumbnail",
                    original_text=pr["original_text"],
                    corrected_text=pr["corrected_text"],
                    effective_text=pr["effective_text"],
                    engine_name=pr["engine_name"],
                    engine_version=pr["engine_version"],
                    language_detected=pr["language_detected"],
                    avg_confidence=pr["avg_confidence"],
                    regions=regions,
                    processed_at=pr["ocr_processed_at"],
                    entities=entities_by_page.get(pr["id"], []),
                )
            )

        assoc_rows = conn.execute(
            """
            SELECT
                da.*,
                CASE WHEN da.document_a_id = ? THEN db.original_filename ELSE d_a.original_filename END AS related_filename,
                CASE WHEN da.document_a_id = ? THEN da.document_b_id ELSE da.document_a_id END AS related_document_id,
                CASE WHEN da.document_a_id = ? THEN db.doc_type ELSE d_a.doc_type END AS related_doc_type
            FROM document_associations da
            JOIN documents d_a ON d_a.id = da.document_a_id
            JOIN documents db ON db.id = da.document_b_id
            WHERE da.document_a_id = ? OR da.document_b_id = ?
            ORDER BY da.confidence DESC
            """,
            (document_id, document_id, document_id, document_id, document_id),
        ).fetchall()

        associations = []
        for ar in assoc_rows:
            try:
                signals = json.loads(ar["match_signals"] or "[]")
            except Exception:
                signals = []
            associations.append(
                {
                    "id": ar["id"],
                    "related_document_id": ar["related_document_id"],
                    "related_filename": ar["related_filename"],
                    "related_doc_type": ar["related_doc_type"],
                    "signals": signals,
                    "confidence": ar["confidence"],
                    "status": ar["status"],
                    "needs_verification": bool(ar["needs_verification"]),
                }
            )

        cluster_row = conn.execute(
            """
            SELECT sc.id, sc.cluster_name
            FROM cluster_members cm
            JOIN student_clusters sc ON sc.id = cm.cluster_id
            WHERE cm.document_id = ?
            ORDER BY cm.confidence DESC
            LIMIT 1
            """,
            (document_id,),
        ).fetchone()
        if not cluster_row and (doc_row["manual_cluster_name"] or "").strip():
            cluster_row = conn.execute(
                """
                SELECT id, cluster_name FROM student_clusters
                WHERE project_id = ? AND normalized_name = ?
                LIMIT 1
                """,
                (doc_row["project_id"], doc_row["manual_cluster_name"].strip().lower()),
            ).fetchone()

        return DocumentDetailOut(
            document=_row_to_doc(doc_row),
            project_name=doc_row["project_name"],
            batch_name=doc_row["batch_name"],
            student_cluster_id=cluster_row["id"] if cluster_row else None,
            student_cluster_name=cluster_row["cluster_name"] if cluster_row else None,
            pages=pages,
            entities=all_entities,
            associations=associations,
        )


@router.delete("/api/documents/{document_id}")
def delete_document(document_id: str) -> dict:
    with db_session() as conn:
        ok = safe_delete_document(conn, document_id, settings)
        if not ok:
            raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True, "document_id": document_id}


@router.post("/api/documents/{document_id}/reprocess")
def reprocess_document(document_id: str, request: Request) -> dict:
    with db_session() as conn:
        ok = requeue_document(conn, document_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Document not found")
    _wake_worker(request)
    return {"queued": True, "document_id": document_id}


@router.post("/api/documents/{document_id}/open")
def open_original_document(document_id: str) -> dict:
    with db_session() as conn:
        row = conn.execute(
            "SELECT file_path, original_filename FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        file_path = resolve_data_path(row["file_path"], settings)
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Original source file is missing from disk")

    system = platform.system().lower()
    try:
        if system == "linux":
            subprocess.Popen(
                ["xdg-open", str(file_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        elif system == "darwin":
            subprocess.Popen(["open", str(file_path)], start_new_session=True)
        elif system == "windows":
            os.startfile(str(file_path))  # type: ignore[attr-defined]
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Failed to launch system viewer: {exc}")

    return {"opened": True, "path": str(file_path)}


@router.get("/api/documents/{document_id}/download")
def download_original_document(document_id: str):
    with db_session() as conn:
        row = conn.execute(
            "SELECT file_path, original_filename, mime_type FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Document not found")
        file_path = resolve_data_path(row["file_path"], settings)
        if not file_path.exists():
            raise HTTPException(status_code=404, detail="Original file not found")
    return FileResponse(
        path=str(file_path),
        media_type=row["mime_type"],
        filename=row["original_filename"],
    )


@router.get("/api/pages/{page_id}/thumbnail")
def get_page_thumbnail(page_id: str):
    with db_session() as conn:
        row = conn.execute(
            "SELECT thumbnail_path, image_path FROM pages WHERE id = ?",
            (page_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Page not found")
        thumb_path = resolve_data_path(row["thumbnail_path"], settings)
        if not thumb_path.exists():
            thumb_path = resolve_data_path(row["image_path"], settings)
        if not thumb_path.exists():
            raise HTTPException(status_code=404, detail="Thumbnail file not found")
    return FileResponse(
        path=str(thumb_path),
        media_type="image/webp" if thumb_path.suffix == ".webp" else "image/png",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/api/pages/{page_id}/image")
def get_page_image(page_id: str):
    with db_session() as conn:
        row = conn.execute("SELECT image_path FROM pages WHERE id = ?", (page_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Page not found")
        img_path = resolve_data_path(row["image_path"], settings)
        if not img_path.exists():
            raise HTTPException(status_code=404, detail="Page image not found")
    return FileResponse(
        path=str(img_path),
        media_type=detect_mime_type(img_path),
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/api/pages/{page_id}/download")
def download_page_image(page_id: str):
    """Download an individual rendered page image with its sequence code filename."""
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT pg.image_path, pg.page_number, pg.sequence_code, pg.doc_type,
                   d.original_filename
            FROM pages pg
            JOIN documents d ON d.id = pg.document_id
            WHERE pg.id = ?
            """,
            (page_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Page not found")
        img_path = resolve_data_path(row["image_path"], settings)
        if not img_path.exists():
            raise HTTPException(status_code=404, detail="Page image not found")

    ext = img_path.suffix or ".jpg"
    seq_code = (row["sequence_code"] or "").strip()
    doc_tok = format_seq_token(Path(row["original_filename"]).stem, "page", max_len=40)
    if seq_code:
        dl_name = f"{seq_code}_{doc_tok}_p{row['page_number']:03d}{ext}"
    else:
        dl_name = f"{doc_tok}_p{row['page_number']:03d}{ext}"

    return FileResponse(
        path=str(img_path),
        media_type=detect_mime_type(img_path),
        filename=dl_name,
    )


@router.get("/api/documents/{document_id}/download-images")
def download_document_images(document_id: str, background_tasks: BackgroundTasks):
    """Download all pages of a document as images (direct image for 1 page, uncompressed ZIP for multi-page)."""
    with db_session() as conn:
        doc = conn.execute(
            "SELECT id, original_filename, sequence_code FROM documents WHERE id = ?",
            (document_id,),
        ).fetchone()
        if not doc:
            raise HTTPException(status_code=404, detail="Document not found")
        pages = conn.execute(
            """
            SELECT id, page_number, image_path, sequence_code, doc_type
            FROM pages
            WHERE document_id = ?
            ORDER BY page_number ASC
            """,
            (document_id,),
        ).fetchall()

    existing: list[tuple[Any, Path]] = []
    for pg in pages:
        fp = resolve_data_path(pg["image_path"], settings)
        if fp.exists():
            existing.append((pg, fp))
    if not existing:
        raise HTTPException(status_code=404, detail="No rendered page images available for this document")

    if len(existing) == 1:
        pg, fp = existing[0]
        seq_code = (pg["sequence_code"] or "").strip()
        doc_tok = format_seq_token(Path(doc["original_filename"]).stem, "page", max_len=40)
        dl_name = f"{seq_code}_{doc_tok}{fp.suffix}" if seq_code else f"{doc_tok}_p{pg['page_number']:03d}{fp.suffix}"
        return FileResponse(path=str(fp), media_type=detect_mime_type(fp), filename=dl_name)

    exports_dir = settings.cache_dir / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    doc_tok = format_seq_token(Path(doc["original_filename"]).stem, "document", max_len=40)
    zip_name = f"{doc['sequence_code'] or doc_tok}_images.zip"
    zip_path = exports_dir / f"{uuid.uuid4().hex}_{zip_name}"

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for pg, fp in existing:
            prefix = pg["sequence_code"] or f"{doc_tok}_p{pg['page_number']:03d}"
            arc_name = f"{prefix}_{pg['doc_type']}_p{pg['page_number']:03d}{fp.suffix}"
            zf.write(fp, arcname=arc_name)

    background_tasks.add_task(lambda p=zip_path: p.unlink(missing_ok=True))
    return FileResponse(path=str(zip_path), media_type="application/zip", filename=zip_name)


@router.patch("/api/pages/{page_id}/ocr")
def correct_page_ocr(page_id: str, payload: OcrCorrectionRequest) -> dict:
    now = utc_now()
    with db_session() as conn:
        page_row = conn.execute(
            "SELECT id, document_id, project_id, batch_id FROM pages WHERE id = ?",
            (page_id,),
        ).fetchone()
        if not page_row:
            raise HTTPException(status_code=404, detail="Page not found")

        doc_id = page_row["document_id"]
        proj_id = page_row["project_id"]
        batch_id = page_row["batch_id"]

        corrected = payload.corrected_text
        norm_text = normalize_text(corrected)

        existing_ocr = conn.execute(
            "SELECT id FROM ocr_results WHERE page_id = ?",
            (page_id,),
        ).fetchone()
        if existing_ocr:
            conn.execute(
                """
                UPDATE ocr_results
                SET corrected_text = ?, effective_text = ?, normalized_text = ?, updated_at = ?
                WHERE page_id = ?
                """,
                (corrected, corrected, norm_text, now, page_id),
            )
        else:
            conn.execute(
                """
                INSERT INTO ocr_results (
                    id, page_id, document_id, project_id, batch_id,
                    original_text, corrected_text, normalized_text, effective_text,
                    engine_name, engine_version, language_detected, avg_confidence,
                    regions_json, processed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, 'manual', '1.0', 'mixed', 1.0, '[]', ?, ?)
                """,
                (str(uuid.uuid4()), page_id, doc_id, proj_id, batch_id, corrected, norm_text, corrected, now, now),
            )

        # Re-extract entities for this page from corrected text
        conn.execute("DELETE FROM entities WHERE page_id = ?", (page_id,))
        for ent in extract_entities(corrected):
            conn.execute(
                """
                INSERT INTO entities (
                    id, document_id, page_id, project_id, batch_id,
                    field_name, original_value, normalized_value, source_text, confidence, verified, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    str(uuid.uuid4()),
                    doc_id,
                    page_id,
                    proj_id,
                    batch_id,
                    ent.field_name,
                    ent.original_value,
                    ent.normalized_value,
                    ent.source_text,
                    ent.confidence,
                    now,
                ),
            )

        # Re-classify document & update FTS5 index immediately
        all_doc_text_rows = conn.execute(
            "SELECT effective_text FROM ocr_results WHERE document_id = ?",
            (doc_id,),
        ).fetchall()
        combined_text = "\n".join(r["effective_text"] for r in all_doc_text_rows)
        doc_info = conn.execute("SELECT original_filename FROM documents WHERE id = ?", (doc_id,)).fetchone()
        doc_type, doc_conf = classify_document(combined_text, doc_info["original_filename"] if doc_info else "")
        conn.execute(
            "UPDATE documents SET doc_type = ?, doc_type_confidence = ?, updated_at = ? WHERE id = ?",
            (doc_type, doc_conf, now, doc_id),
        )

        upsert_page_fts(conn, page_id)
        compute_document_associations(conn, proj_id, doc_id)

    return {"updated": True, "page_id": page_id, "effective_text": corrected}
