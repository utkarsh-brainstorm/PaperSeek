from __future__ import annotations

import json
import os
import platform
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from backend.core.config import Settings, settings as default_settings
from backend.core.database import (
    SCHEMA_VERSION,
    get_connection,
    init_db,
    upsert_page_fts,
    utc_now,
)
from backend.core.paths import ensure_batch_dirs, make_slug, safe_join
from backend.services.sequence_service import resequence_project

_UNCOMPRESSED_MEDIA_EXTS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".tif",
    ".tiff",
    ".pdf",
}


def _safe_extract_zip(zip_path: Path, extract_dir: Path) -> None:
    if not zipfile.is_zipfile(zip_path):
        raise ValueError("Selected file is not a valid PaperSeek snapshot ZIP archive")
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        for member in zf.infolist():
            if member.is_dir():
                continue
            raw_parts = [p for p in member.filename.replace("\\", "/").split("/") if p]
            if not raw_parts:
                continue
            target = safe_join(extract_dir, *raw_parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def _normalize_db_paths_posix(conn: sqlite3.Connection) -> None:
    """Normalize backslash Windows paths to portable POSIX forward slashes inside snapshot DB."""
    conn.execute("UPDATE documents SET file_path = REPLACE(file_path, '\\', '/') WHERE file_path LIKE '%\\%'")
    conn.execute("UPDATE pages SET image_path = REPLACE(image_path, '\\', '/') WHERE image_path LIKE '%\\%'")
    conn.execute("UPDATE pages SET thumbnail_path = REPLACE(thumbnail_path, '\\', '/') WHERE thumbnail_path LIKE '%\\%'")


def _resolve_stage_rel_path(stage_root: Path, rel_path: str) -> Path | None:
    clean = (rel_path or "").replace("\\", "/").strip("/")
    if not clean:
        return None
    parts = [p for p in clean.split("/") if p]
    if not parts:
        return None
    try:
        candidate = safe_join(stage_root, *parts)
        return candidate if candidate.exists() and candidate.is_file() else None
    except Exception:
        return None


def _rebuild_fts_if_needed(conn: sqlite3.Connection) -> None:
    page_count = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
    fts_count = conn.execute("SELECT COUNT(*) FROM pages_fts").fetchone()[0]
    if page_count != fts_count:
        conn.execute("DELETE FROM pages_fts")
        rows = conn.execute("SELECT id FROM pages").fetchall()
        for r in rows:
            upsert_page_fts(conn, r["id"])


def create_app_snapshot(
    cfg: Settings = default_settings,
    settings_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Create a full cross-platform portable snapshot ZIP containing:
      - snapshot_manifest.json
      - consistent SQLite hot backup (database/paperseek.db) with POSIX paths
      - all managed project documents, rendered pages, thumbnails, metadata (projects/**)
    """
    cfg.backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    tmp_db = cfg.backups_dir / f"paperseek_snap_{ts}_{uuid.uuid4().hex[:6]}.db"
    zip_name = f"paperseek_snapshot_{ts}.zip"
    zip_path = cfg.backups_dir / zip_name

    src_conn = sqlite3.connect(str(cfg.db_path))
    dst_conn = sqlite3.connect(str(tmp_db))
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    snap_conn = get_connection(db_path=tmp_db, cfg=cfg)
    try:
        _normalize_db_paths_posix(snap_conn)
        counts = {
            "projects": int(snap_conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]),
            "batches": int(snap_conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0]),
            "documents": int(snap_conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]),
            "pages": int(snap_conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]),
            "entities": int(snap_conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]),
            "student_clusters": int(snap_conn.execute("SELECT COUNT(*) FROM student_clusters").fetchone()[0]),
        }
        snap_conn.commit()
    finally:
        snap_conn.close()

    manifest = {
        "format": "paperseek-snapshot",
        "schema_version": SCHEMA_VERSION,
        "app_version": cfg.app_version,
        "source_os": platform.system(),
        "created_at": utc_now(),
        "counts": counts,
        "portable_settings": {
            k: v
            for k, v in (settings_snapshot or {}).items()
            if k in ("ocr_engine", "ocr_lang", "render_dpi", "enable_preprocessing", "enable_clustering", "theme")
        },
    }

    try:
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr(
                "snapshot_manifest.json",
                json.dumps(manifest, indent=2),
                compress_type=zipfile.ZIP_DEFLATED,
            )
            zf.write(tmp_db, arcname="database/paperseek.db", compress_type=zipfile.ZIP_DEFLATED)
            if cfg.projects_dir.exists():
                for file_path in cfg.projects_dir.rglob("*"):
                    if file_path.is_file():
                        arc = (Path("projects") / file_path.relative_to(cfg.projects_dir)).as_posix()
                        comp = (
                            zipfile.ZIP_STORED
                            if file_path.suffix.lower() in _UNCOMPRESSED_MEDIA_EXTS
                            else zipfile.ZIP_DEFLATED
                        )
                        zf.write(file_path, arcname=arc, compress_type=comp)
    finally:
        tmp_db.unlink(missing_ok=True)
        for ext in ("-wal", "-shm"):
            Path(str(tmp_db) + ext).unlink(missing_ok=True)

    return {
        "created": True,
        "filename": zip_name,
        "path": str(zip_path),
        "size_bytes": zip_path.stat().st_size,
        "counts": counts,
        "download_url": f"/api/backup/download/{zip_name}",
    }


def _open_snapshot_stage(zip_path: Path, cfg: Settings) -> tuple[Path, Path, dict[str, Any]]:
    stage_dir = cfg.cache_dir / "snapshot_stage" / uuid.uuid4().hex
    _safe_extract_zip(zip_path, stage_dir)

    snap_db = stage_dir / "database" / "paperseek.db"
    if not snap_db.exists():
        # Fallback if a flat backup put paperseek.db at root
        alt_db = stage_dir / "paperseek.db"
        if alt_db.exists():
            snap_db = alt_db
        else:
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise ValueError("Snapshot archive is missing database/paperseek.db")

    manifest_path = stage_dir / "snapshot_manifest.json"
    manifest: dict[str, Any] = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}

    # Upgrade staged snapshot DB schema forward safely if coming from an older version
    stage_cfg = Settings(
        data_dir=stage_dir,
        hardware_mode=cfg.hardware_mode,
    )
    init_db(db_path=snap_db, cfg=stage_cfg)
    return stage_dir, snap_db, manifest


def inspect_snapshot_archive(zip_path: Path, cfg: Settings = default_settings) -> dict[str, Any]:
    """Preview snapshot contents and compute merge overlap with local workspace without modifying data."""
    stage_dir, snap_db, manifest = _open_snapshot_stage(zip_path, cfg)
    try:
        snap_conn = get_connection(db_path=snap_db, cfg=cfg)
        tgt_conn = get_connection(cfg=cfg)
        try:
            snap_projects = snap_conn.execute("SELECT id, name FROM projects").fetchall()
            tgt_proj_names = {
                r["name"].strip().lower()
                for r in tgt_conn.execute("SELECT name FROM projects").fetchall()
            }
            snap_doc_hashes = [
                r["file_hash"]
                for r in snap_conn.execute("SELECT file_hash FROM documents").fetchall()
            ]
            tgt_doc_hashes = {
                r["file_hash"]
                for r in tgt_conn.execute("SELECT file_hash FROM documents").fetchall()
            }

            dup_count = sum(1 for h in snap_doc_hashes if h in tgt_doc_hashes)
            new_doc_count = len(snap_doc_hashes) - dup_count
            snap_counts = {
                "projects": len(snap_projects),
                "batches": int(snap_conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0]),
                "documents": len(snap_doc_hashes),
                "pages": int(snap_conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]),
                "student_clusters": int(snap_conn.execute("SELECT COUNT(*) FROM student_clusters").fetchone()[0]),
            }
            tgt_counts = {
                "projects": len(tgt_proj_names),
                "batches": int(tgt_conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0]),
                "documents": int(tgt_conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]),
                "pages": int(tgt_conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]),
            }
            overlapping_projects = [
                p["name"] for p in snap_projects if p["name"].strip().lower() in tgt_proj_names
            ]
        finally:
            snap_conn.close()
            tgt_conn.close()

        return {
            "valid": True,
            "source_os": manifest.get("source_os", "Unknown"),
            "created_at": manifest.get("created_at", ""),
            "schema_version": manifest.get("schema_version", SCHEMA_VERSION),
            "snapshot_counts": snap_counts,
            "local_counts": tgt_counts,
            "merge_preview": {
                "overlapping_projects": overlapping_projects,
                "new_documents": new_doc_count,
                "duplicate_documents": dup_count,
            },
        }
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)


def _create_safety_backup(cfg: Settings) -> Path | None:
    if not cfg.db_path.exists():
        return None
    cfg.backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    safety = cfg.backups_dir / f"pre_import_safety_{ts}.db"
    src = sqlite3.connect(str(cfg.db_path))
    dst = sqlite3.connect(str(safety))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return safety


def _unique_copy(src: Path, dest_dir: Path, preferred_name: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    cand = dest_dir / preferred_name
    if cand.exists():
        stem = Path(preferred_name).stem
        ext = Path(preferred_name).suffix
        cand = dest_dir / f"{stem}_{uuid.uuid4().hex[:6]}{ext}"
    shutil.copy2(str(src), str(cand))
    return cand


def import_app_snapshot(
    zip_path: Path,
    mode: str = "merge",  # mirror | merge
    cfg: Settings = default_settings,
    worker: Any | None = None,
) -> dict[str, Any]:
    """
    Restore or combine an exported PaperSeek snapshot ZIP cleanly across machines.
      - mirror: replaces local projects + database with the exact snapshot workspace
                (after archiving the previous workspace into trash/pre_mirror_<ts>).
      - merge:  intelligently merges projects, batches, unique documents (deduped by SHA-256),
                pages, OCR results, human corrections, entities, and student clusters into the
                existing local workspace without breaking IDs or sequences.
    """
    norm_mode = (mode or "merge").strip().lower()
    if norm_mode not in ("mirror", "merge"):
        raise ValueError("Import mode must be 'mirror' or 'merge'")

    was_paused = worker.is_paused if worker else False
    if worker is not None:
        worker.pause()
        try:
            worker.ocr_service.release_resources()
        except Exception:
            pass

    safety_backup = _create_safety_backup(cfg)
    stage_dir, snap_db, manifest = _open_snapshot_stage(zip_path, cfg)

    try:
        if norm_mode == "mirror":
            ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
            archive_dir = cfg.trash_dir / f"pre_mirror_{ts}"
            archive_dir.mkdir(parents=True, exist_ok=True)

            if cfg.projects_dir.exists() and any(cfg.projects_dir.iterdir()):
                shutil.move(str(cfg.projects_dir), str(archive_dir / "projects"))
            cfg.projects_dir.mkdir(parents=True, exist_ok=True)

            staged_projects = stage_dir / "projects"
            if staged_projects.exists():
                for child in staged_projects.iterdir():
                    target = cfg.projects_dir / child.name
                    if target.exists():
                        shutil.rmtree(target, ignore_errors=True)
                    shutil.move(str(child), str(target))

            if cfg.db_path.exists():
                shutil.copy2(str(cfg.db_path), str(archive_dir / "paperseek.db"))
            for ext in ("-wal", "-shm"):
                sidecar = Path(str(cfg.db_path) + ext)
                if sidecar.exists():
                    sidecar.unlink(missing_ok=True)

            cfg.database_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(snap_db), str(cfg.db_path))

            init_db(db_path=cfg.db_path, cfg=cfg)
            conn = get_connection(cfg=cfg)
            try:
                _normalize_db_paths_posix(conn)
                _rebuild_fts_if_needed(conn)
                counts = {
                    "projects": int(conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]),
                    "batches": int(conn.execute("SELECT COUNT(*) FROM batches").fetchone()[0]),
                    "documents": int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]),
                    "pages": int(conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]),
                }
                conn.commit()
            finally:
                conn.close()

            if worker is not None:
                worker.recover_incomplete_jobs()

            return {
                "imported": True,
                "mode": "mirror",
                "safety_backup": str(safety_backup) if safety_backup else "",
                **counts,
            }

        # Smart Merge Mode
        snap_conn = get_connection(db_path=snap_db, cfg=cfg)
        tgt_conn = get_connection(cfg=cfg)
        stats = {
            "projects_added": 0,
            "batches_added": 0,
            "documents_imported": 0,
            "documents_skipped_duplicate": 0,
            "pages_imported": 0,
            "clusters_merged": 0,
        }

        try:
            proj_map: dict[str, tuple[str, str]] = {}  # snap_proj_id -> (tgt_proj_id, tgt_proj_folder)
            batch_map: dict[str, tuple[str, str]] = {}  # snap_batch_id -> (tgt_batch_id, tgt_batch_folder)
            doc_map: dict[str, str] = {}
            page_map: dict[str, str] = {}
            touched_projects: set[str] = set()
            merged_fts_page_ids: list[str] = []

            # 1) Projects
            snap_projects = snap_conn.execute("SELECT * FROM projects").fetchall()
            existing_proj_ids = {
                r["id"] for r in tgt_conn.execute("SELECT id FROM projects").fetchall()
            }
            existing_proj_folders = {
                r["folder_name"] for r in tgt_conn.execute("SELECT folder_name FROM projects").fetchall()
            }
            for sp in snap_projects:
                match = tgt_conn.execute(
                    "SELECT id, folder_name FROM projects WHERE id = ? OR LOWER(TRIM(name)) = LOWER(TRIM(?))",
                    (sp["id"], sp["name"]),
                ).fetchone()
                if match:
                    proj_map[sp["id"]] = (match["id"], match["folder_name"])
                    (cfg.projects_dir / match["folder_name"]).mkdir(parents=True, exist_ok=True)
                else:
                    tgt_pid = sp["id"] if sp["id"] not in existing_proj_ids else str(uuid.uuid4())
                    existing_proj_ids.add(tgt_pid)
                    folder = sp["folder_name"]
                    if folder in existing_proj_folders or (cfg.projects_dir / folder).exists():
                        folder = make_slug(sp["name"], tgt_pid)
                    existing_proj_folders.add(folder)
                    (cfg.projects_dir / folder).mkdir(parents=True, exist_ok=True)
                    tgt_conn.execute(
                        """
                        INSERT INTO projects (id, name, description, folder_name, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (tgt_pid, sp["name"], sp["description"], folder, sp["created_at"], sp["updated_at"]),
                    )
                    proj_map[sp["id"]] = (tgt_pid, folder)
                    stats["projects_added"] += 1

            # 2) Batches
            snap_batches = snap_conn.execute("SELECT * FROM batches").fetchall()
            existing_batch_ids = {
                r["id"] for r in tgt_conn.execute("SELECT id FROM batches").fetchall()
            }
            for sb in snap_batches:
                if sb["project_id"] not in proj_map:
                    continue
                tgt_pid, tgt_p_folder = proj_map[sb["project_id"]]
                match_b = tgt_conn.execute(
                    """
                    SELECT id, folder_name FROM batches
                    WHERE project_id = ? AND (id = ? OR LOWER(TRIM(name)) = LOWER(TRIM(?)))
                    """,
                    (tgt_pid, sb["id"], sb["name"]),
                ).fetchone()
                if match_b:
                    batch_map[sb["id"]] = (match_b["id"], match_b["folder_name"])
                    ensure_batch_dirs(tgt_p_folder, match_b["folder_name"], cfg)
                else:
                    tgt_bid = sb["id"] if sb["id"] not in existing_batch_ids else str(uuid.uuid4())
                    existing_batch_ids.add(tgt_bid)
                    taken_bf = {
                        r["folder_name"]
                        for r in tgt_conn.execute(
                            "SELECT folder_name FROM batches WHERE project_id = ?", (tgt_pid,)
                        ).fetchall()
                    }
                    b_folder = sb["folder_name"]
                    if b_folder in taken_bf or (cfg.projects_dir / tgt_p_folder / b_folder).exists():
                        b_folder = make_slug(sb["name"], tgt_bid)
                    ensure_batch_dirs(tgt_p_folder, b_folder, cfg)
                    tgt_conn.execute(
                        """
                        INSERT INTO batches (id, project_id, name, description, folder_name, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (tgt_bid, tgt_pid, sb["name"], sb["description"], b_folder, sb["created_at"], sb["updated_at"]),
                    )
                    batch_map[sb["id"]] = (tgt_bid, b_folder)
                    stats["batches_added"] += 1

            # 3) Documents, Pages, OCR Results, Entities, Jobs
            existing_doc_ids = {r["id"] for r in tgt_conn.execute("SELECT id FROM documents").fetchall()}
            existing_page_ids = {r["id"] for r in tgt_conn.execute("SELECT id FROM pages").fetchall()}
            snap_docs = snap_conn.execute(
                "SELECT * FROM documents ORDER BY sequence_number ASC, source_timestamp ASC, imported_at ASC"
            ).fetchall()

            for sd in snap_docs:
                if sd["project_id"] not in proj_map or sd["batch_id"] not in batch_map:
                    continue
                tgt_pid, tgt_p_folder = proj_map[sd["project_id"]]
                tgt_bid, tgt_b_folder = batch_map[sd["batch_id"]]

                dup_row = tgt_conn.execute(
                    "SELECT id FROM documents WHERE batch_id = ? AND file_hash = ?",
                    (tgt_bid, sd["file_hash"]),
                ).fetchone()
                if dup_row:
                    tgt_did = dup_row["id"]
                    doc_map[sd["id"]] = tgt_did
                    stats["documents_skipped_duplicate"] += 1
                    snap_pages = snap_conn.execute(
                        "SELECT id, page_number FROM pages WHERE document_id = ?", (sd["id"],)
                    ).fetchall()
                    tgt_pages = {
                        int(r["page_number"]): r["id"]
                        for r in tgt_conn.execute(
                            "SELECT id, page_number FROM pages WHERE document_id = ?", (tgt_did,)
                        ).fetchall()
                    }
                    for spg in snap_pages:
                        if int(spg["page_number"]) in tgt_pages:
                            page_map[spg["id"]] = tgt_pages[int(spg["page_number"])]
                    continue

                tgt_did = sd["id"] if sd["id"] not in existing_doc_ids else str(uuid.uuid4())
                existing_doc_ids.add(tgt_did)
                doc_map[sd["id"]] = tgt_did
                touched_projects.add(tgt_pid)

                dirs = ensure_batch_dirs(tgt_p_folder, tgt_b_folder, cfg)
                src_doc_file = _resolve_stage_rel_path(stage_dir, sd["file_path"])
                if src_doc_file is not None:
                    copied_doc = _unique_copy(src_doc_file, dirs["documents"], Path(sd["stored_filename"]).name)
                    new_file_rel = copied_doc.resolve().relative_to(cfg.data_dir.resolve()).as_posix()
                    new_stored_name = copied_doc.name
                else:
                    new_file_rel = sd["file_path"]
                    new_stored_name = sd["stored_filename"]

                tgt_conn.execute(
                    """
                    INSERT INTO documents (
                        id, project_id, batch_id, original_filename, stored_filename,
                        file_path, file_ext, mime_type, file_size, file_hash,
                        page_count, doc_type, doc_type_confidence, status, error_message,
                        needs_review, quality_flags, manual_cluster_name,
                        source_timestamp, sequence_number, sequence_code,
                        imported_at, processed_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?, ?, ?)
                    """,
                    (
                        tgt_did,
                        tgt_pid,
                        tgt_bid,
                        sd["original_filename"],
                        new_stored_name,
                        new_file_rel,
                        sd["file_ext"],
                        sd["mime_type"],
                        sd["file_size"],
                        sd["file_hash"],
                        sd["page_count"],
                        sd["doc_type"],
                        sd["doc_type_confidence"],
                        sd["status"],
                        sd["error_message"],
                        sd["needs_review"],
                        sd["quality_flags"],
                        sd["manual_cluster_name"] if "manual_cluster_name" in sd.keys() else "",
                        sd["source_timestamp"] if "source_timestamp" in sd.keys() else sd["imported_at"],
                        sd["imported_at"],
                        sd["processed_at"],
                        sd["updated_at"],
                    ),
                )
                stats["documents_imported"] += 1

                # Copy pages for this document
                snap_pages = snap_conn.execute(
                    "SELECT * FROM pages WHERE document_id = ? ORDER BY page_number ASC",
                    (sd["id"],),
                ).fetchall()
                for spg in snap_pages:
                    tgt_pgid = spg["id"] if spg["id"] not in existing_page_ids else str(uuid.uuid4())
                    existing_page_ids.add(tgt_pgid)
                    page_map[spg["id"]] = tgt_pgid

                    src_img = _resolve_stage_rel_path(stage_dir, spg["image_path"])
                    if src_img is not None:
                        img_name = f"{tgt_did}_p{int(spg['page_number']):04d}{src_img.suffix}"
                        cp_img = _unique_copy(src_img, dirs["pages"], img_name)
                        new_img_rel = cp_img.resolve().relative_to(cfg.data_dir.resolve()).as_posix()
                    else:
                        new_img_rel = spg["image_path"]

                    src_thumb = _resolve_stage_rel_path(stage_dir, spg["thumbnail_path"])
                    if src_thumb is not None:
                        th_name = f"{tgt_did}_p{int(spg['page_number']):04d}{src_thumb.suffix}"
                        cp_th = _unique_copy(src_thumb, dirs["thumbnails"], th_name)
                        new_thumb_rel = cp_th.resolve().relative_to(cfg.data_dir.resolve()).as_posix()
                    else:
                        new_thumb_rel = spg["thumbnail_path"]

                    tgt_conn.execute(
                        """
                        INSERT INTO pages (
                            id, document_id, project_id, batch_id, page_number,
                            image_path, thumbnail_path, width, height, image_hash,
                            blur_score, brightness_score, quality_flags, ocr_status,
                            doc_type, doc_type_confidence,
                            source_timestamp, sequence_number, sequence_code,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', ?, ?)
                        """,
                        (
                            tgt_pgid,
                            tgt_did,
                            tgt_pid,
                            tgt_bid,
                            spg["page_number"],
                            new_img_rel,
                            new_thumb_rel,
                            spg["width"],
                            spg["height"],
                            spg["image_hash"],
                            spg["blur_score"],
                            spg["brightness_score"],
                            spg["quality_flags"],
                            spg["ocr_status"],
                            spg["doc_type"] if "doc_type" in spg.keys() else "other",
                            spg["doc_type_confidence"] if "doc_type_confidence" in spg.keys() else 0.0,
                            spg["source_timestamp"] if "source_timestamp" in spg.keys() else sd["imported_at"],
                            spg["created_at"],
                            spg["updated_at"],
                        ),
                    )
                    stats["pages_imported"] += 1
                    merged_fts_page_ids.append(tgt_pgid)

                    ocr_row = snap_conn.execute(
                        "SELECT * FROM ocr_results WHERE page_id = ?", (spg["id"],)
                    ).fetchone()
                    if ocr_row:
                        tgt_conn.execute(
                            """
                            INSERT INTO ocr_results (
                                id, page_id, document_id, project_id, batch_id,
                                original_text, corrected_text, normalized_text, effective_text,
                                engine_name, engine_version, language_detected, avg_confidence,
                                regions_json, processed_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(uuid.uuid4()),
                                tgt_pgid,
                                tgt_did,
                                tgt_pid,
                                tgt_bid,
                                ocr_row["original_text"],
                                ocr_row["corrected_text"],
                                ocr_row["normalized_text"],
                                ocr_row["effective_text"],
                                ocr_row["engine_name"],
                                ocr_row["engine_version"],
                                ocr_row["language_detected"],
                                ocr_row["avg_confidence"],
                                ocr_row["regions_json"],
                                ocr_row["processed_at"],
                                ocr_row["updated_at"],
                            ),
                        )

                    for ent in snap_conn.execute(
                        "SELECT * FROM entities WHERE page_id = ?", (spg["id"],)
                    ).fetchall():
                        tgt_conn.execute(
                            """
                            INSERT INTO entities (
                                id, document_id, page_id, project_id, batch_id,
                                field_name, original_value, normalized_value, source_text,
                                confidence, verified, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                str(uuid.uuid4()),
                                tgt_did,
                                tgt_pgid,
                                tgt_pid,
                                tgt_bid,
                                ent["field_name"],
                                ent["original_value"],
                                ent["normalized_value"],
                                ent["source_text"],
                                ent["confidence"],
                                ent["verified"],
                                ent["created_at"],
                            ),
                        )

                job_row = snap_conn.execute(
                    "SELECT * FROM processing_jobs WHERE document_id = ? LIMIT 1", (sd["id"],)
                ).fetchone()
                if job_row:
                    tgt_conn.execute(
                        """
                        INSERT INTO processing_jobs (
                            id, document_id, project_id, batch_id, status,
                            current_page, total_pages, attempts, error_message, log_lines,
                            created_at, started_at, finished_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            tgt_did,
                            tgt_pid,
                            tgt_bid,
                            job_row["status"],
                            job_row["current_page"],
                            job_row["total_pages"],
                            job_row["attempts"],
                            job_row["error_message"],
                            job_row["log_lines"],
                            job_row["created_at"],
                            job_row["started_at"],
                            job_row["finished_at"],
                            job_row["updated_at"],
                        ),
                    )

            # 4) Merge Document Associations & Student Clusters
            for da in snap_conn.execute("SELECT * FROM document_associations").fetchall():
                if da["project_id"] in proj_map and da["document_a_id"] in doc_map and da["document_b_id"] in doc_map:
                    a_id = doc_map[da["document_a_id"]]
                    b_id = doc_map[da["document_b_id"]]
                    if a_id == b_id:
                        continue
                    lo, hi = (a_id, b_id) if a_id < b_id else (b_id, a_id)
                    tgt_conn.execute(
                        """
                        INSERT OR IGNORE INTO document_associations (
                            id, project_id, document_a_id, document_b_id,
                            match_signals, confidence, status, needs_verification, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            proj_map[da["project_id"]][0],
                            lo,
                            hi,
                            da["match_signals"],
                            da["confidence"],
                            da["status"],
                            da["needs_verification"],
                            da["created_at"],
                            da["updated_at"],
                        ),
                    )

            cluster_map: dict[str, str] = {}
            for sc in snap_conn.execute("SELECT * FROM student_clusters").fetchall():
                if sc["project_id"] not in proj_map:
                    continue
                tgt_pid = proj_map[sc["project_id"]][0]
                existing_cl = tgt_conn.execute(
                    "SELECT id FROM student_clusters WHERE project_id = ? AND normalized_name = ?",
                    (tgt_pid, sc["normalized_name"]),
                ).fetchone()
                if existing_cl:
                    cluster_map[sc["id"]] = existing_cl["id"]
                else:
                    new_cid = str(uuid.uuid4())
                    tgt_conn.execute(
                        """
                        INSERT INTO student_clusters (
                            id, project_id, cluster_name, normalized_name,
                            admission_number, father_name, mother_name, date_of_birth,
                            confidence, needs_verification, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            new_cid,
                            tgt_pid,
                            sc["cluster_name"],
                            sc["normalized_name"],
                            sc["admission_number"],
                            sc["father_name"],
                            sc["mother_name"],
                            sc["date_of_birth"],
                            sc["confidence"],
                            sc["needs_verification"],
                            sc["created_at"],
                            sc["updated_at"],
                        ),
                    )
                    cluster_map[sc["id"]] = new_cid
                    stats["clusters_merged"] += 1

            for cm in snap_conn.execute("SELECT * FROM cluster_members").fetchall():
                if (
                    cm["cluster_id"] in cluster_map
                    and cm["project_id"] in proj_map
                    and cm["document_id"] in doc_map
                    and cm["page_id"] in page_map
                ):
                    tgt_conn.execute(
                        """
                        INSERT OR IGNORE INTO cluster_members (
                            id, cluster_id, project_id, document_id, page_id,
                            match_signals, confidence, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            cluster_map[cm["cluster_id"]],
                            proj_map[cm["project_id"]][0],
                            doc_map[cm["document_id"]],
                            page_map[cm["page_id"]],
                            cm["match_signals"],
                            cm["confidence"],
                            cm["created_at"],
                        ),
                    )

            # 5) Assign non-colliding chronological sequence codes & rebuild FTS for newly merged pages
            for tgt_pid in touched_projects:
                resequence_project(tgt_conn, tgt_pid, cfg=cfg, only_missing=True)
            for pid in merged_fts_page_ids:
                upsert_page_fts(tgt_conn, pid)

            tgt_conn.commit()
        except Exception:
            tgt_conn.rollback()
            raise
        finally:
            snap_conn.close()
            tgt_conn.close()

        return {
            "imported": True,
            "mode": "merge",
            "safety_backup": str(safety_backup) if safety_backup else "",
            **stats,
        }
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)
        if worker is not None and not was_paused:
            worker.resume()
            worker.notify()
