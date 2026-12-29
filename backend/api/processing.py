from __future__ import annotations

import csv
import io
import json
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from backend.core.config import settings
from backend.core.database import db_session, utc_now
from backend.core.paths import safe_join
from backend.models.schemas import (
    DashboardOut,
    ModelSetupRequest,
    ProcessingStatusOut,
    ProjectOut,
    SettingsUpdate,
    SnapshotPathRequest,
)
from backend.services.hardware import detect_hardware
from backend.services.model_manager import (
    delete_cached_model,
    empty_trash_and_cache,
    get_models_status,
    get_storage_breakdown,
    start_model_setup,
)
from backend.services.snapshot_service import (
    create_app_snapshot,
    import_app_snapshot,
    inspect_snapshot_archive,
)

router = APIRouter(tags=["processing_and_system"])


@router.get("/api/health")
def health_check(request: Request) -> dict[str, Any]:
    worker = getattr(request.app.state, "worker", None)
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.app_version,
        "worker_running": bool(worker and worker.is_running),
        "ocr_engine": worker.active_engine_name if worker else settings.ocr_engine,
        "hardware_mode": worker.hardware_mode if worker else "cpu",
    }


@router.get("/api/hardware")
def get_hardware_info() -> dict[str, Any]:
    return detect_hardware(settings.hardware_mode).to_dict()


@router.get("/api/dashboard", response_model=DashboardOut)
def get_dashboard() -> DashboardOut:
    with db_session() as conn:
        counts = conn.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM projects) AS total_projects,
                (SELECT COUNT(*) FROM batches) AS total_batches,
                (SELECT COUNT(*) FROM documents) AS total_documents,
                (SELECT COUNT(*) FROM pages) AS total_pages,
                (SELECT COUNT(*) FROM ocr_results) AS indexed_pages,
                (SELECT COUNT(*) FROM processing_jobs WHERE status IN ('IMPORTED', 'QUEUED')) AS queued_jobs,
                (SELECT COUNT(*) FROM processing_jobs WHERE status IN ('PROCESSING', 'OCR_COMPLETED', 'INDEXED')) AS processing_jobs,
                (SELECT COUNT(*) FROM documents WHERE status = 'FAILED') AS failed_documents,
                (SELECT COUNT(*) FROM documents WHERE needs_review = 1) AS needs_review_documents
            """
        ).fetchone()

        recent_rows = conn.execute(
            """
            SELECT
                d.id, d.original_filename, d.doc_type, d.status, d.page_count,
                COALESCE(d.sequence_code, '') AS sequence_code,
                d.imported_at, d.project_id, d.batch_id,
                p.name AS project_name, b.name AS batch_name,
                (SELECT pg.id FROM pages pg WHERE pg.document_id = d.id ORDER BY pg.page_number ASC LIMIT 1) AS first_page_id
            FROM documents d
            JOIN projects p ON p.id = d.project_id
            JOIN batches b ON b.id = d.batch_id
            ORDER BY d.imported_at DESC
            LIMIT 12
            """
        ).fetchall()

        proj_rows = conn.execute(
            """
            SELECT
                p.*,
                (SELECT COUNT(*) FROM batches b WHERE b.project_id = p.id) AS batch_count,
                (SELECT COUNT(*) FROM documents d WHERE d.project_id = p.id) AS document_count,
                (SELECT COUNT(*) FROM pages pg WHERE pg.project_id = p.id) AS page_count
            FROM projects p
            ORDER BY p.updated_at DESC, p.name ASC
            """
        ).fetchall()

        projects = [
            ProjectOut(
                id=r["id"],
                name=r["name"],
                description=r["description"],
                folder_name=r["folder_name"],
                batch_count=r["batch_count"],
                document_count=r["document_count"],
                page_count=r["page_count"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
            )
            for r in proj_rows
        ]

        return DashboardOut(
            total_projects=counts["total_projects"],
            total_batches=counts["total_batches"],
            total_documents=counts["total_documents"],
            total_pages=counts["total_pages"],
            indexed_pages=counts["indexed_pages"],
            queued_jobs=counts["queued_jobs"],
            processing_jobs=counts["processing_jobs"],
            failed_documents=counts["failed_documents"],
            needs_review_documents=counts["needs_review_documents"],
            recent_documents=[dict(r) for r in recent_rows],
            projects=projects,
        )


@router.get("/api/processing/status", response_model=ProcessingStatusOut)
def get_processing_status(request: Request, limit: int = Query(default=60, ge=1, le=200)) -> ProcessingStatusOut:
    worker = getattr(request.app.state, "worker", None)
    with db_session() as conn:
        counts = conn.execute(
            """
            SELECT
                SUM(CASE WHEN status IN ('IMPORTED', 'QUEUED') THEN 1 ELSE 0 END) AS queued_count,
                SUM(CASE WHEN status IN ('PROCESSING', 'OCR_COMPLETED', 'INDEXED') THEN 1 ELSE 0 END) AS processing_count,
                SUM(CASE WHEN status = 'COMPLETED' THEN 1 ELSE 0 END) AS completed_count,
                SUM(CASE WHEN status = 'FAILED' THEN 1 ELSE 0 END) AS failed_count
            FROM processing_jobs
            """
        ).fetchone()

        job_rows = conn.execute(
            """
            SELECT
                j.*,
                d.original_filename,
                p.name AS project_name,
                b.name AS batch_name
            FROM processing_jobs j
            JOIN documents d ON d.id = j.document_id
            JOIN projects p ON p.id = j.project_id
            JOIN batches b ON b.id = j.batch_id
            ORDER BY
                CASE j.status
                    WHEN 'PROCESSING' THEN 0
                    WHEN 'OCR_COMPLETED' THEN 1
                    WHEN 'INDEXED' THEN 2
                    WHEN 'QUEUED' THEN 3
                    WHEN 'FAILED' THEN 4
                    ELSE 5
                END,
                j.updated_at DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()

        jobs = []
        current_job = None
        for r in job_rows:
            item = dict(r)
            try:
                item["logs"] = json.loads(item.pop("log_lines", "[]") or "[]")
            except Exception:
                item["logs"] = []
            jobs.append(item)
            if item["status"] in ("PROCESSING", "OCR_COMPLETED", "INDEXED") and current_job is None:
                current_job = item

    return ProcessingStatusOut(
        worker_running=bool(worker and worker.is_running),
        paused=bool(worker and worker.is_paused),
        active_engine=worker.active_engine_name if worker else settings.ocr_engine,
        hardware_mode=worker.hardware_mode if worker else "cpu",
        gpu_loaded=bool(worker and worker.ocr_service.is_gpu_loaded),
        queued_count=int(counts["queued_count"] or 0),
        processing_count=int(counts["processing_count"] or 0),
        completed_count=int(counts["completed_count"] or 0),
        failed_count=int(counts["failed_count"] or 0),
        current_job=current_job,
        jobs=jobs,
    )


@router.post("/api/processing/pause")
def pause_processing(request: Request) -> dict:
    worker = getattr(request.app.state, "worker", None)
    if worker:
        worker.pause()
    return {"paused": True}


@router.post("/api/processing/resume")
def resume_processing(request: Request) -> dict:
    worker = getattr(request.app.state, "worker", None)
    if worker:
        worker.resume()
    return {"paused": False}


@router.post("/api/processing/release-gpu")
def release_gpu_memory(request: Request) -> dict:
    """Manually unload the isolated GPU OCR worker / CUDA context immediately to free VRAM."""
    worker = getattr(request.app.state, "worker", None)
    released = False
    if worker:
        released = worker.ocr_service.release_resources()
    return {"released": released, "gpu_loaded": bool(worker and worker.ocr_service.is_gpu_loaded)}


@router.post("/api/processing/retry-failed")
def retry_failed_jobs(request: Request, batch_id: str | None = Query(default=None)) -> dict:
    now = utc_now()
    with db_session() as conn:
        if batch_id:
            rows = conn.execute(
                "SELECT id, document_id FROM processing_jobs WHERE status = 'FAILED' AND batch_id = ?",
                (batch_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, document_id FROM processing_jobs WHERE status = 'FAILED'"
            ).fetchall()

        for r in rows:
            conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'QUEUED', error_message = '', updated_at = ?
                WHERE id = ?
                """,
                (now, r["id"]),
            )
            conn.execute(
                """
                UPDATE documents
                SET status = 'QUEUED', error_message = '', updated_at = ?
                WHERE id = ?
                """,
                (now, r["document_id"]),
            )

    worker = getattr(request.app.state, "worker", None)
    if worker:
        worker.notify()
    return {"retried": len(rows)}


@router.post("/api/processing/jobs/{job_id}/cancel")
def cancel_job(job_id: str) -> dict:
    now = utc_now()
    with db_session() as conn:
        job = conn.execute("SELECT * FROM processing_jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            raise HTTPException(status_code=404, detail="Job not found")
        if job["status"] not in ("IMPORTED", "QUEUED"):
            raise HTTPException(status_code=400, detail="Only queued jobs can be cancelled")
        conn.execute(
            "UPDATE processing_jobs SET status = 'CANCELLED', updated_at = ? WHERE id = ?",
            (now, job_id),
        )
        conn.execute(
            "UPDATE documents SET status = 'CANCELLED', updated_at = ? WHERE id = ?",
            (now, job["document_id"]),
        )
    return {"cancelled": True, "job_id": job_id}


def _default_app_settings() -> dict[str, Any]:
    return {
        "ocr_engine": settings.ocr_engine,
        "ocr_lang": settings.ocr_lang,
        "hardware_mode": settings.hardware_mode,
        "use_gpu": settings.use_gpu,
        "enable_preprocessing": settings.enable_preprocessing,
        "enable_clustering": settings.enable_clustering,
        "enable_experimental_classifier": settings.enable_experimental_classifier,
        "enable_experimental_extractor": settings.enable_experimental_extractor,
        "render_dpi": settings.render_dpi,
        "theme": "light",
        "vlm_enabled": settings.vlm_enabled,
        "vlm_endpoint": settings.vlm_endpoint,
        "vlm_model": settings.vlm_model,
    }


def load_effective_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    out = _default_app_settings()
    rows = conn.execute("SELECT key, value FROM application_settings").fetchall()
    for r in rows:
        try:
            out[r["key"]] = json.loads(r["value"])
        except Exception:
            out[r["key"]] = r["value"]
    return out


@router.get("/api/settings")
def get_settings() -> dict[str, Any]:
    with db_session() as conn:
        eff = load_effective_settings(conn)
    eff["data_dir"] = str(settings.data_dir)
    eff["hardware_profile"] = detect_hardware(str(eff.get("hardware_mode", settings.hardware_mode))).to_dict()
    return eff


@router.patch("/api/settings")
def update_settings(payload: SettingsUpdate, request: Request) -> dict[str, Any]:
    now = utc_now()
    updates = payload.model_dump(exclude_none=True)
    with db_session() as conn:
        for k, v in updates.items():
            conn.execute(
                """
                INSERT INTO application_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (k, json.dumps(v), now),
            )
        eff = load_effective_settings(conn)

    # Apply runtime settings to active config/worker
    settings.ocr_engine = str(eff["ocr_engine"])
    settings.ocr_lang = str(eff["ocr_lang"])
    settings.hardware_mode = str(eff.get("hardware_mode", "auto"))
    settings.use_gpu = bool(eff["use_gpu"])
    settings.enable_preprocessing = bool(eff["enable_preprocessing"])
    settings.enable_clustering = bool(eff.get("enable_clustering", False))
    settings.enable_experimental_classifier = bool(eff.get("enable_experimental_classifier", False))
    settings.enable_experimental_extractor = bool(eff.get("enable_experimental_extractor", False))
    settings.render_dpi = int(eff["render_dpi"])
    settings.vlm_enabled = bool(eff["vlm_enabled"])
    settings.vlm_endpoint = str(eff["vlm_endpoint"])
    settings.vlm_model = str(eff["vlm_model"])

    worker = getattr(request.app.state, "worker", None)
    if worker:
        worker.reload_settings()

    eff["data_dir"] = str(settings.data_dir)
    eff["hardware_profile"] = detect_hardware(settings.hardware_mode).to_dict()
    return eff


@router.post("/api/backup")
def create_backup() -> dict[str, Any]:
    """Create a consistent SQLite hot backup + projects archive in data/backups."""
    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    tmp_db = settings.backups_dir / f"paperseek_{ts}.db"
    zip_path = settings.backups_dir / f"paperseek_backup_{ts}.zip"

    # Consistent online SQLite backup
    src_conn = sqlite3.connect(str(settings.db_path))
    dst_conn = sqlite3.connect(str(tmp_db))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    try:
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(tmp_db, arcname="database/paperseek.db")
            if settings.projects_dir.exists():
                for file_path in settings.projects_dir.rglob("*"):
                    if file_path.is_file():
                        arc = Path("projects") / file_path.relative_to(settings.projects_dir)
                        zf.write(file_path, arcname=str(arc))
    finally:
        tmp_db.unlink(missing_ok=True)

    return {
        "created": True,
        "filename": zip_path.name,
        "path": str(zip_path),
        "size_bytes": zip_path.stat().st_size,
        "download_url": f"/api/backup/download/{zip_path.name}",
    }


@router.get("/api/backup/download/{filename}")
def download_backup(filename: str):
    path = safe_join(settings.backups_dir, Path(filename).name)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Backup file not found")
    return FileResponse(path=str(path), media_type="application/zip", filename=path.name)


@router.get("/api/export/metadata")
def export_metadata(
    project_id: str | None = Query(default=None),
    batch_id: str | None = Query(default=None),
):
    clauses = ["1=1"]
    params: list[Any] = []
    if project_id:
        clauses.append("d.project_id = ?")
        params.append(project_id)
    if batch_id:
        clauses.append("d.batch_id = ?")
        params.append(batch_id)

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT
                d.id, d.original_filename, d.doc_type, d.status, d.page_count,
                COALESCE(d.sequence_code, '') AS sequence_code,
                COALESCE(d.source_timestamp, '') AS source_timestamp,
                d.file_size, d.file_hash, d.imported_at, d.processed_at,
                p.name AS project_name, b.name AS batch_name
            FROM documents d
            JOIN projects p ON p.id = d.project_id
            JOIN batches b ON b.id = d.batch_id
            WHERE {" AND ".join(clauses)}
            ORDER BY p.name,
                     CASE WHEN d.sequence_number > 0 THEN 0 ELSE 1 END ASC,
                     d.sequence_number ASC,
                     d.original_filename ASC
            """,
            params,
        ).fetchall()

        ent_rows = conn.execute(
            "SELECT document_id, field_name, original_value FROM entities"
        ).fetchall()
        ent_map: dict[str, list[str]] = {}
        for er in ent_rows:
            ent_map.setdefault(er["document_id"], []).append(
                f"{er['field_name']}={er['original_value']}"
            )

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Document ID",
            "Project",
            "Batch",
            "Filename",
            "Document Type",
            "Status",
            "Pages",
            "File Size (Bytes)",
            "SHA-256",
            "Imported At",
            "Processed At",
            "Extracted Entities",
            "Sequence Code",
            "Source Timestamp",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["id"],
                r["project_name"],
                r["batch_name"],
                r["original_filename"],
                r["doc_type"],
                r["status"],
                r["page_count"],
                r["file_size"],
                r["file_hash"],
                r["imported_at"],
                r["processed_at"],
                "; ".join(ent_map.get(r["id"], [])),
                r["sequence_code"],
                r["source_timestamp"],
            ]
        )
    buf.seek(buf_pos := 0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="paperseek_metadata.csv"'},
    )


# ---------------------------------------------------------------------------
# Portable App Snapshot Export & Smart Mirror / Merge Import
# ---------------------------------------------------------------------------


@router.post("/api/snapshot/export")
def export_app_snapshot() -> dict[str, Any]:
    with db_session() as conn:
        eff = load_effective_settings(conn)
    return create_app_snapshot(settings, settings_snapshot=eff)


async def _save_temp_upload_zip(upload: UploadFile) -> Path:
    tmp_dir = settings.cache_dir / "snapshot_uploads" / uuid.uuid4().hex
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp_zip = tmp_dir / "snapshot.zip"
    with tmp_zip.open("wb") as out_f:
        while chunk := await upload.read(262144):
            out_f.write(chunk)
    return tmp_zip


@router.post("/api/snapshot/inspect")
async def inspect_snapshot_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    tmp_zip = await _save_temp_upload_zip(file)
    try:
        return inspect_snapshot_archive(tmp_zip, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        shutil.rmtree(tmp_zip.parent, ignore_errors=True)


@router.post("/api/snapshot/inspect-path")
def inspect_snapshot_local_path(payload: SnapshotPathRequest) -> dict[str, Any]:
    p = Path(payload.path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="Snapshot file not found")
    try:
        return inspect_snapshot_archive(p, settings)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/api/snapshot/import")
async def import_snapshot_upload(
    request: Request,
    mode: str = Form("merge"),
    file: UploadFile = File(...),
) -> dict[str, Any]:
    tmp_zip = await _save_temp_upload_zip(file)
    worker = getattr(request.app.state, "worker", None)
    try:
        return import_app_snapshot(tmp_zip, mode=mode, cfg=settings, worker=worker)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        shutil.rmtree(tmp_zip.parent, ignore_errors=True)


@router.post("/api/snapshot/import-path")
def import_snapshot_local_path(payload: SnapshotPathRequest, request: Request) -> dict[str, Any]:
    p = Path(payload.path).expanduser().resolve()
    if not p.exists() or not p.is_file():
        raise HTTPException(status_code=404, detail="Snapshot file not found")
    worker = getattr(request.app.state, "worker", None)
    try:
        return import_app_snapshot(p, mode=payload.mode, cfg=settings, worker=worker)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------------------------------------------------------------------------
# Storage Breakdown & On-Demand OCR Model Manager
# ---------------------------------------------------------------------------


@router.get("/api/storage")
def storage_overview() -> dict[str, Any]:
    return get_storage_breakdown(settings)


@router.post("/api/storage/empty-trash")
def empty_storage_trash() -> dict[str, Any]:
    freed = empty_trash_and_cache(settings)
    return {"emptied": True, "freed_bytes": freed}


@router.get("/api/models/status")
def models_status() -> dict[str, Any]:
    return get_models_status(settings)


@router.post("/api/models/setup")
def models_setup(payload: ModelSetupRequest, request: Request) -> dict[str, Any]:
    # Save preferred language_pack / hardware_mode cleanly when user triggers setup
    now = utc_now()
    with db_session() as conn:
        for k, v in (
            ("ocr_lang", payload.language_pack),
            ("hardware_mode", payload.hardware_mode),
            ("use_gpu", payload.hardware_mode != "cpu"),
        ):
            conn.execute(
                """
                INSERT INTO application_settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (k, json.dumps(v), now),
            )
    settings.ocr_lang = payload.language_pack
    settings.hardware_mode = payload.hardware_mode
    settings.use_gpu = payload.hardware_mode != "cpu"
    worker = getattr(request.app.state, "worker", None)
    if worker:
        worker.reload_settings()
    return start_model_setup(
        language_pack=payload.language_pack,
        hardware_mode=payload.hardware_mode,
        cfg=settings,
    )


@router.delete("/api/models/{model_id}")
def remove_model(model_id: str, request: Request) -> dict[str, Any]:
    worker = getattr(request.app.state, "worker", None)
    if worker:
        worker.ocr_service.release_resources()
    ok = delete_cached_model(model_id, settings)
    if not ok:
        raise HTTPException(status_code=404, detail="Model not found in local cache")
    return {"deleted": True, "model_id": model_id}
