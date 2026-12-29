from __future__ import annotations

import json
import os
import shutil
import sqlite3
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from backend.core.config import Settings, settings as default_settings
from backend.core.paths import SUPPORTED_EXTENSIONS, safe_join
from backend.models.schemas import ImportFileResult
from backend.services.import_service import import_local_file_to_batch
from backend.services.sequence_service import extract_source_timestamp, normalize_iso_utc


_ANDROID_LABEL_TO_CORE: dict[str, tuple[str, str]] = {
    "aadhar": ("identity_document", "Aadhar"),
    "aadhaar": ("identity_document", "Aadhar"),
    "identity_document": ("identity_document", "Aadhar"),
    "tc": ("transfer_certificate", "TC"),
    "transfer_certificate": ("transfer_certificate", "TC"),
    "samagra": ("samagra_id", "Samagra"),
    "samagra_id": ("samagra_id", "Samagra"),
    "marksheet": ("marksheet", "Marksheet"),
    "other": ("other", "Other"),
}


def _map_verified_label(raw: str | None) -> tuple[str, str] | None:
    cleaned = (raw or "").strip().lower()
    if not cleaned:
        return None
    return _ANDROID_LABEL_TO_CORE.get(cleaned)


def import_bundle_zip_to_batch(
    conn: sqlite3.Connection,
    *,
    project_id: str,
    batch_id: str,
    zip_path: Path,
    cfg: Settings = default_settings,
) -> list[ImportFileResult]:
    """
    Safely unpack a PaperSeek Capture (.zip) bundle (or generic image/PDF zip)
    and import its files into the target batch, preserving manual cluster names.
    """
    if not zipfile.is_zipfile(zip_path):
        return [
            ImportFileResult(
                filename=zip_path.name,
                status="error",
                message="Invalid or corrupted ZIP archive",
            )
        ]

    extract_dir = cfg.cache_dir / "bundles" / str(uuid.uuid4())
    extract_dir.mkdir(parents=True, exist_ok=True)
    results: list[ImportFileResult] = []

    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                # Zip-slip traversal guard
                target = safe_join(extract_dir, *Path(member.filename).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(member, "r") as src, target.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                try:
                    dt = datetime(*member.date_time, tzinfo=timezone.utc).timestamp()
                    os.utime(target, (dt, dt))
                except Exception:
                    pass

        manifest_path = extract_dir / "manifest.json"
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}

            if manifest.get("app") == "paperseek-android":
                mode = manifest.get("mode", "auto_index")
                clusters = manifest.get("clusters", [])
                staged_entries: list[tuple[str, int, str, Path, str, tuple[str, str] | None]] = []
                idx_counter = 0
                for cl in clusters:
                    cluster_name = (cl.get("name") or "").strip() if mode == "manual_cluster" else ""
                    for pg in cl.get("pages", []):
                        rel_file = pg.get("file", "")
                        if not rel_file:
                            continue
                        try:
                            img_path = safe_join(extract_dir, *Path(rel_file).parts)
                        except Exception:
                            continue
                        if not img_path.exists() or img_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                            continue

                        display_name = (
                            f"{cluster_name} - {img_path.name}" if cluster_name else img_path.name
                        )
                        raw_ts = str(pg.get("timestamp_iso") or "").strip()
                        sort_ts = normalize_iso_utc(raw_ts) if raw_ts else extract_source_timestamp(img_path)
                        verified_lbl = _map_verified_label(
                            pg.get("verified_doc_type")
                            or pg.get("prelabeled_doc_type")
                            or pg.get("doc_type")
                        )
                        staged_entries.append(
                            (sort_ts, idx_counter, cluster_name, img_path, display_name, verified_lbl)
                        )
                        idx_counter += 1

                # Retain exact chronological capture sequence
                staged_entries.sort(key=lambda item: (item[0], item[1]))
                for sort_ts, _idx, cluster_name, img_path, display_name, verified_lbl in staged_entries:
                    res = import_local_file_to_batch(
                        conn,
                        project_id=project_id,
                        batch_id=batch_id,
                        source_path=img_path,
                        original_filename=display_name,
                        source_timestamp=sort_ts,
                        cfg=cfg,
                    )
                    if res.document_id:
                        if cluster_name:
                            conn.execute(
                                "UPDATE documents SET manual_cluster_name = ? WHERE id = ?",
                                (cluster_name, res.document_id),
                            )
                        if verified_lbl is not None:
                            core_dt, exp_dt = verified_lbl
                            conn.execute(
                                """
                                UPDATE documents
                                SET doc_type = ?,
                                    doc_type_confidence = 1.0,
                                    experimental_doc_type = ?,
                                    experimental_confidence = 100.0,
                                    doc_type_locked = 1,
                                    doc_type_source = 'android_user'
                                WHERE id = ?
                                """,
                                (core_dt, exp_dt, res.document_id),
                            )
                    results.append(res)
                return results

        # Generic ZIP fallback: sort files by authentic source timestamp (EXIF / PDF ModDate / member mtime)
        generic_files = [
            fp
            for fp in extract_dir.rglob("*")
            if fp.is_file() and fp.suffix.lower() in SUPPORTED_EXTENSIONS
        ]
        stamped_generic = [
            (extract_source_timestamp(fp), fp.name, fp) for fp in generic_files
        ]
        stamped_generic.sort(key=lambda item: (item[0], item[1]))
        for sort_ts, _name, file_path in stamped_generic:
            res = import_local_file_to_batch(
                conn,
                project_id=project_id,
                batch_id=batch_id,
                source_path=file_path,
                original_filename=file_path.name,
                source_timestamp=sort_ts,
                cfg=cfg,
            )
            results.append(res)
        return results
    finally:
        shutil.rmtree(extract_dir, ignore_errors=True)
