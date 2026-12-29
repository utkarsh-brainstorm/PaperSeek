from __future__ import annotations

import gc
import json
import logging
import os
import queue
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from backend.core.config import Settings, settings as default_settings
from backend.core.database import (
    db_session,
    delete_document_fts,
    upsert_page_fts,
    utc_now,
)
from backend.core.paths import ensure_batch_dirs
from backend.services.clustering import (
    attach_manual_cluster_for_document,
    rebuild_project_clusters,
)
from backend.services.entity_extraction import (
    classify_document,
    extract_entities,
    normalize_text,
)
from backend.services.experimental_classifier import ExperimentalClassifierService
from backend.services.experimental_extractor import ExperimentalExtractorService
from backend.services.import_service import resolve_data_path
from backend.services.matching import compute_document_associations
from backend.services.ocr_service import OcrResult, OcrService
from backend.services.pdf_service import RenderedPage, render_document_pages
from backend.services.preprocessing import PageQualityMetrics, preprocess_for_ocr
from backend.services.sequence_service import (
    assign_next_sequences_for_document,
    format_sequence_code,
    normalize_iso_utc,
)
from backend.services.structured_db_inserter import (
    insert_structured_extraction_record,
    make_page_sequence_key,
    reconcile_cluster_aadhar_roles,
    upsert_experimental_classification,
)
from backend.services.thumbnail_service import compute_dhash, generate_thumbnail

logger = logging.getLogger("paperseek.worker")


@dataclass
class _PreparedPage:
    rendered: RenderedPage
    page_id: str
    thumb_path_rel: str
    image_path_rel: str
    width: int
    height: int
    img_hash: str
    pre_img: Any
    q_metrics: PageQualityMetrics


@dataclass
class _PreparedJob:
    job: dict
    total_pages: int
    pages_iter: Any  # generator/queue of _PreparedPage | Exception | None


class ProcessingWorker:
    def __init__(self, cfg: Settings = default_settings) -> None:
        self.cfg = cfg
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._pause_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._prefetch_thread: threading.Thread | None = None
        self.ocr_service = OcrService(cfg)
        self.exp_classifier = ExperimentalClassifierService(cfg)
        self.exp_extractor = ExperimentalExtractorService(cfg)
        self._cpu_pool: ThreadPoolExecutor | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    @property
    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    @property
    def active_engine_name(self) -> str:
        return self.ocr_service.active_engine_name

    @property
    def hardware_mode(self) -> str:
        return self.ocr_service.hardware_mode

    def start(self) -> None:
        if self.is_running:
            return
        self.recover_incomplete_jobs()
        self._stop_event.clear()
        cpu_workers = min(6, max(2, os.cpu_count() or 4))
        self._cpu_pool = ThreadPoolExecutor(max_workers=cpu_workers, thread_name_prefix="PSPrep")
        self._thread = threading.Thread(
            target=self._run_loop, name="PaperSeekOCRWorker", daemon=True
        )
        self._thread.start()
        self.notify()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._thread is not None:
            self._thread.join(timeout=timeout)
        if self._prefetch_thread is not None:
            self._prefetch_thread.join(timeout=2.0)
        if self._cpu_pool is not None:
            self._cpu_pool.shutdown(wait=False)
            self._cpu_pool = None
        self.ocr_service.release_resources()

    def pause(self) -> None:
        self._pause_event.set()

    def resume(self) -> None:
        self._pause_event.clear()
        self.notify()

    def notify(self) -> None:
        self._wake_event.set()

    def reload_settings(self) -> None:
        self.ocr_service.reload()
        self.exp_classifier.reload()
        self.exp_extractor.reload()

    def recover_incomplete_jobs(self) -> int:
        """Safely recover jobs interrupted mid-flight when application closed/crashed."""
        now = utc_now()
        with db_session(cfg=self.cfg) as conn:
            stuck_jobs = conn.execute(
                """
                SELECT id, document_id, status, log_lines
                FROM processing_jobs
                WHERE status IN ('IMPORTED', 'PROCESSING', 'OCR_COMPLETED', 'INDEXED')
                """
            ).fetchall()

            for job in stuck_jobs:
                try:
                    logs = json.loads(job["log_lines"] or "[]")
                except Exception:
                    logs = []
                logs.append(
                    {
                        "ts": now,
                        "event": "RECOVERED",
                        "detail": f"Recovered interrupted job from state {job['status']}",
                    }
                )
                conn.execute(
                    """
                    UPDATE processing_jobs
                    SET status = 'QUEUED', current_page = 0, log_lines = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (json.dumps(logs[-30:]), now, job["id"]),
                )
                conn.execute(
                    """
                    UPDATE documents
                    SET status = 'QUEUED', updated_at = ?
                    WHERE id = ?
                    """,
                    (now, job["document_id"]),
                )

            orphan_docs = conn.execute(
                """
                SELECT d.id, d.project_id, d.batch_id
                FROM documents d
                WHERE d.status IN ('IMPORTED', 'PROCESSING', 'OCR_COMPLETED', 'INDEXED')
                  AND NOT EXISTS (
                      SELECT 1 FROM processing_jobs j
                      WHERE j.document_id = d.id AND j.status = 'QUEUED'
                  )
                """
            ).fetchall()
            for od in orphan_docs:
                conn.execute(
                    "UPDATE documents SET status = 'QUEUED', updated_at = ? WHERE id = ?",
                    (now, od["id"]),
                )
                conn.execute(
                    """
                    INSERT INTO processing_jobs (
                        id, document_id, project_id, batch_id, status,
                        current_page, total_pages, attempts, error_message, log_lines,
                        created_at, started_at, finished_at, updated_at
                    ) VALUES (?, ?, ?, ?, 'QUEUED', 0, 0, 0, '', ?, ?, '', '', ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        od["id"],
                        od["project_id"],
                        od["batch_id"],
                        json.dumps([{"ts": now, "event": "RECOVERED", "detail": "Orphan document re-queued"}]),
                        now,
                        now,
                    ),
                )

            recovered = len(stuck_jobs) + len(orphan_docs)
            if recovered:
                logger.info("Recovered %d interrupted processing job(s)", recovered)
            return recovered

    def _append_job_log(self, job_id: str, event: str, detail: str) -> None:
        now = utc_now()
        with db_session(cfg=self.cfg) as conn:
            row = conn.execute(
                "SELECT log_lines FROM processing_jobs WHERE id = ?", (job_id,)
            ).fetchone()
            try:
                logs = json.loads(row["log_lines"] or "[]") if row else []
            except Exception:
                logs = []
            logs.append({"ts": now, "event": event, "detail": detail})
            conn.execute(
                "UPDATE processing_jobs SET log_lines = ?, updated_at = ? WHERE id = ?",
                (json.dumps(logs[-30:]), now, job_id),
            )

    def _claim_next_job(self) -> dict | None:
        now = utc_now()
        with db_session(cfg=self.cfg) as conn:
            row = conn.execute(
                """
                SELECT
                    j.*,
                    d.file_path, d.original_filename, d.file_ext,
                    COALESCE(d.source_timestamp, '') AS source_timestamp,
                    COALESCE(d.manual_cluster_name, '') AS manual_cluster_name,
                    COALESCE(d.doc_type_locked, 0) AS doc_type_locked,
                    COALESCE(d.doc_type, 'other') AS pre_doc_type,
                    COALESCE(d.experimental_doc_type, '') AS pre_exp_doc_type,
                    COALESCE(d.doc_type_source, 'auto') AS doc_type_source,
                    p.name AS project_name,
                    p.folder_name AS project_folder,
                    b.name AS batch_name,
                    b.folder_name AS batch_folder
                FROM processing_jobs j
                JOIN documents d ON d.id = j.document_id
                JOIN projects p ON p.id = j.project_id
                JOIN batches b ON b.id = j.batch_id
                WHERE j.status IN ('IMPORTED', 'QUEUED')
                ORDER BY COALESCE(NULLIF(d.source_timestamp, ''), d.imported_at) ASC,
                         j.created_at ASC,
                         d.original_filename ASC
                LIMIT 1
                """
            ).fetchone()
            if not row:
                return None

            conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'PROCESSING', attempts = attempts + 1, started_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, row["id"]),
            )
            conn.execute(
                "UPDATE documents SET status = 'PROCESSING', updated_at = ? WHERE id = ?",
                (now, row["document_id"]),
            )
            return dict(row)

    def _mark_job_failed(self, job_id: str, document_id: str, error_msg: str) -> None:
        now = utc_now()
        safe_err = (error_msg or "Unknown processing error")[:500]
        with db_session(cfg=self.cfg) as conn:
            conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'FAILED', error_message = ?, finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (safe_err, now, now, job_id),
            )
            conn.execute(
                """
                UPDATE documents
                SET status = 'FAILED', error_message = ?, updated_at = ?
                WHERE id = ?
                """,
                (safe_err, now, document_id),
            )
        self._append_job_log(job_id, "FAILED", safe_err)

    def _prepare_single_page(
        self,
        rp: RenderedPage,
        doc_id: str,
        thumbs_dir,
    ) -> _PreparedPage:
        page_id = str(uuid.uuid4())
        thumb_path = thumbs_dir / f"{doc_id}_p{rp.page_number:04d}.webp"
        w, h = generate_thumbnail(
            rp.image_path,
            thumb_path,
            width=self.cfg.thumbnail_width,
            quality=self.cfg.thumbnail_quality,
        )
        img_hash = compute_dhash(rp.image_path)
        pre_img, q_metrics = preprocess_for_ocr(
            rp.image_path, enable_enhancement=self.cfg.enable_preprocessing
        )
        rel_img = rp.image_path.resolve().relative_to(self.cfg.data_dir.resolve()).as_posix()
        rel_thumb = thumb_path.resolve().relative_to(self.cfg.data_dir.resolve()).as_posix()
        return _PreparedPage(
            rendered=rp,
            page_id=page_id,
            thumb_path_rel=rel_thumb,
            image_path_rel=rel_img,
            width=w,
            height=h,
            img_hash=img_hash,
            pre_img=pre_img,
            q_metrics=q_metrics,
        )

    def _stage_job_for_ocr(self, job: dict) -> _PreparedJob:
        """Render pages and launch parallel CPU preprocessing asynchronously in the CPU pool."""
        job_id = job["id"]
        doc_id = job["document_id"]
        source_path = resolve_data_path(job["file_path"], self.cfg)
        if not source_path.exists():
            raise FileNotFoundError(f"Source file missing: {job['original_filename']}")

        dirs = ensure_batch_dirs(job["project_folder"], job["batch_folder"], self.cfg)
        self._append_job_log(job_id, "PROCESSING", "Rendering document pages")

        page_q: queue.Queue[_PreparedPage | Exception | None] = queue.Queue(maxsize=12)
        pool = self._cpu_pool

        def _render_and_feed() -> None:
            try:
                rendered_pages = render_document_pages(
                    source_path=source_path,
                    pages_dir=dirs["pages"],
                    doc_id=doc_id,
                    dpi=self.cfg.render_dpi,
                    max_dim=self.cfg.max_image_dim,
                )
                total_pages = len(rendered_pages)
                if total_pages == 0:
                    raise ValueError("Document produced 0 renderable pages")

                now = utc_now()
                with db_session(cfg=self.cfg) as conn:
                    # Preserve page sequence numbers if document is being reprocessed
                    prev_rows = conn.execute(
                        "SELECT page_number, sequence_number, sequence_code FROM pages WHERE document_id = ? AND sequence_number > 0",
                        (doc_id,),
                    ).fetchall()
                    if prev_rows:
                        job["_prev_page_seq"] = {
                            int(r["page_number"]): (int(r["sequence_number"]), str(r["sequence_code"]))
                            for r in prev_rows
                        }
                    delete_document_fts(conn, doc_id)
                    conn.execute("DELETE FROM entities WHERE document_id = ?", (doc_id,))
                    conn.execute("DELETE FROM pages WHERE document_id = ?", (doc_id,))
                    conn.execute(
                        "UPDATE processing_jobs SET total_pages = ?, updated_at = ? WHERE id = ?",
                        (total_pages, now, job_id),
                    )
                    conn.execute(
                        "UPDATE documents SET page_count = ?, updated_at = ? WHERE id = ?",
                        (total_pages, now, doc_id),
                    )

                if pool is not None and total_pages > 1:
                    futs = [
                        pool.submit(self._prepare_single_page, rp, doc_id, dirs["thumbnails"])
                        for rp in rendered_pages
                    ]
                    for fut in futs:
                        if self._stop_event.is_set():
                            break
                        page_q.put(fut.result())
                else:
                    for rp in rendered_pages:
                        if self._stop_event.is_set():
                            break
                        page_q.put(self._prepare_single_page(rp, doc_id, dirs["thumbnails"]))
            except Exception as exc:
                page_q.put(exc)
            finally:
                page_q.put(None)

        if pool is not None:
            pool.submit(_render_and_feed)
        else:
            threading.Thread(target=_render_and_feed, daemon=True).start()

        return _PreparedJob(job=job, total_pages=0, pages_iter=page_q)

    def _run_loop(self) -> None:
        logger.info("PaperSeek cross-document pipelined worker started")
        # Buffer up to 8 prepared single-page/multi-page jobs ahead so CPU prep overlaps 100% with GPU OCR
        prepared_jobs_q: queue.Queue[_PreparedJob | tuple[dict, Exception]] = queue.Queue(maxsize=8)

        def prefetch_jobs() -> None:
            while not self._stop_event.is_set():
                if self._pause_event.is_set():
                    self._wake_event.wait(timeout=0.6)
                    self._wake_event.clear()
                    continue
                job = self._claim_next_job()
                if not job:
                    self._wake_event.wait(timeout=0.8)
                    self._wake_event.clear()
                    continue
                try:
                    prep_job = self._stage_job_for_ocr(job)
                    prepared_jobs_q.put(prep_job)
                except Exception as exc:
                    prepared_jobs_q.put((job, exc))

        self._prefetch_thread = threading.Thread(
            target=prefetch_jobs, name="PaperSeekJobPrefetch", daemon=True
        )
        self._prefetch_thread.start()

        last_activity = time.monotonic()
        while not self._stop_event.is_set():
            try:
                item = prepared_jobs_q.get(timeout=0.8)
            except queue.Empty:
                if self.ocr_service.is_gpu_loaded and (time.monotonic() - last_activity) >= 3.5:
                    try:
                        with db_session(cfg=self.cfg) as conn:
                            pending = conn.execute(
                                "SELECT COUNT(*) FROM processing_jobs WHERE status IN ('IMPORTED', 'QUEUED', 'PROCESSING')"
                            ).fetchone()[0]
                        if pending == 0:
                            self.ocr_service.release_resources()
                    except Exception:
                        pass
                continue

            if isinstance(item, tuple):
                failed_job, exc = item
                logger.exception("Prefetch error in job %s", failed_job["id"], exc_info=exc)
                self._mark_job_failed(failed_job["id"], failed_job["document_id"], str(exc))
                last_activity = time.monotonic()
                continue

            try:
                self._consume_prepared_job(item)
            except Exception as exc:
                logger.exception("Unhandled error in processing job %s", item.job["id"])
                self._mark_job_failed(item.job["id"], item.job["document_id"], str(exc))
            finally:
                gc.collect()
                last_activity = time.monotonic()

    def _persist_page_batch(
        self,
        job: dict,
        items: list[tuple[_PreparedPage, OcrResult]],
    ) -> tuple[set[str], bool, list[str]]:
        doc_id = job["document_id"]
        project_id = job["project_id"]
        batch_id = job["batch_id"]
        job_id = job["id"]
        orig_filename = job["original_filename"]

        flags_acc: set[str] = set()
        needs_review = False
        texts: list[str] = []
        ts_page = utc_now()
        max_page_num = 0

        with db_session(cfg=self.cfg) as conn:
            prev_seq_map: dict[int, tuple[int, str]] = job.get("_prev_page_seq") or {}
            doc_ts = normalize_iso_utc(job.get("source_timestamp") or "") or ts_page
            proj_name = job.get("project_name") or "Project"
            batch_name = job.get("batch_name") or "Batch"
            cur_max_seq = int(
                conn.execute(
                    "SELECT COALESCE(MAX(sequence_number), 0) FROM pages WHERE project_id = ?",
                    (project_id,),
                ).fetchone()[0]
                or 0
            )

            for prep, ocr_out in items:
                rp = prep.rendered
                max_page_num = max(max_page_num, rp.page_number)
                if rp.page_number in prev_seq_map:
                    pg_seq_num, pg_seq_code = prev_seq_map[rp.page_number]
                else:
                    cur_max_seq += 1
                    pg_seq_num = cur_max_seq
                    pg_seq_code = format_sequence_code(proj_name, batch_name, pg_seq_num)

                page_flags = list(prep.q_metrics.quality_flags)
                if (
                    "empty_page" not in page_flags
                    and ocr_out.avg_confidence < 0.55
                    and len(ocr_out.text.strip()) > 0
                ):
                    page_flags.append("low_confidence")
                if page_flags:
                    flags_acc.update(page_flags)
                if "low_confidence" in page_flags or "blurry" in page_flags:
                    needs_review = True

                effective_text = ocr_out.text
                norm_text = normalize_text(effective_text)
                texts.append(effective_text)
                is_locked = bool(job.get("doc_type_locked"))
                if is_locked:
                    page_doc_type = str(job.get("pre_doc_type") or "other")
                    page_doc_conf = 1.0
                    pre_exp_label = str(job.get("pre_exp_doc_type") or "")
                    pre_exp_conf = 100.0 if pre_exp_label else 0.0
                    dt_source = str(job.get("doc_type_source") or "android_user")
                else:
                    page_doc_type, page_doc_conf = classify_document(effective_text, orig_filename)
                    pre_exp_label = ""
                    pre_exp_conf = 0.0
                    dt_source = "auto"

                conn.execute(
                    """
                    INSERT INTO pages (
                        id, document_id, project_id, batch_id, page_number,
                        image_path, thumbnail_path, width, height, image_hash,
                        blur_score, brightness_score, quality_flags, ocr_status,
                        doc_type, doc_type_confidence,
                        experimental_doc_type, experimental_confidence,
                        doc_type_locked, doc_type_source,
                        source_timestamp, sequence_number, sequence_code,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'COMPLETED', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        prep.page_id,
                        doc_id,
                        project_id,
                        batch_id,
                        rp.page_number,
                        prep.image_path_rel,
                        prep.thumb_path_rel,
                        prep.width,
                        prep.height,
                        prep.img_hash,
                        prep.q_metrics.blur_score,
                        prep.q_metrics.brightness_score,
                        json.dumps(page_flags),
                        page_doc_type,
                        page_doc_conf,
                        pre_exp_label,
                        pre_exp_conf,
                        1 if is_locked else 0,
                        dt_source,
                        doc_ts,
                        pg_seq_num,
                        pg_seq_code,
                        ts_page,
                        ts_page,
                    ),
                )

                conn.execute(
                    """
                    INSERT INTO ocr_results (
                        id, page_id, document_id, project_id, batch_id,
                        original_text, corrected_text, normalized_text, effective_text,
                        engine_name, engine_version, language_detected, avg_confidence,
                        regions_json, processed_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        prep.page_id,
                        doc_id,
                        project_id,
                        batch_id,
                        effective_text,
                        norm_text,
                        effective_text,
                        ocr_out.engine_name,
                        ocr_out.engine_version,
                        ocr_out.language_detected,
                        ocr_out.avg_confidence,
                        json.dumps(ocr_out.regions, ensure_ascii=False),
                        ts_page,
                        ts_page,
                    ),
                )

                if self.cfg.enable_entity_extraction and effective_text.strip():
                    for ent in extract_entities(effective_text):
                        conn.execute(
                            """
                            INSERT INTO entities (
                                id, document_id, page_id, project_id, batch_id,
                                field_name, original_value, normalized_value, source_text,
                                confidence, verified, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                            """,
                            (
                                str(uuid.uuid4()),
                                doc_id,
                                prep.page_id,
                                project_id,
                                batch_id,
                                ent.field_name,
                                ent.original_value,
                                ent.normalized_value,
                                ent.source_text,
                                ent.confidence,
                                ts_page,
                            ),
                        )

                upsert_page_fts(conn, prep.page_id)

                # Experimental CPU ONNX Classifier & Structured Extractor (never re-classify locked docs)
                exp_label = pre_exp_label if is_locked else ""
                if not is_locked and self.cfg.enable_experimental_classifier and effective_text.strip():
                    try:
                        pred = self.exp_classifier.predict(effective_text, filename=orig_filename)
                        if pred is not None:
                            seq_key = make_page_sequence_key(
                                pg_seq_code, orig_filename, rp.page_number, prep.page_id
                            )
                            upsert_experimental_classification(
                                conn,
                                sequence_code=seq_key,
                                page_id=prep.page_id,
                                document_id=doc_id,
                                project_id=project_id,
                                batch_id=batch_id,
                                original_filename=orig_filename,
                                prediction=pred,
                            )
                            exp_label = pred.predicted_label
                    except Exception as exc:
                        logger.warning("Experimental classifier skipped on page %s: %s", prep.page_id, exc)

                if (self.cfg.enable_experimental_extractor or is_locked) and effective_text.strip():
                    try:
                        target_type = exp_label
                        if not target_type:
                            if page_doc_type == "identity_document":
                                target_type = "Aadhar"
                            elif page_doc_type == "samagra_id":
                                target_type = "Samagra"

                        if target_type in ("Aadhar", "Samagra"):
                            seq_key = make_page_sequence_key(
                                pg_seq_code, orig_filename, rp.page_number, prep.page_id
                            )
                            cluster_name = str(job.get("manual_cluster_name") or "").strip()
                            regions_str = json.dumps(ocr_out.regions, ensure_ascii=False)
                            if target_type == "Aadhar":
                                rec = self.exp_extractor.extract_aadhar(
                                    sequence_code=seq_key,
                                    page_id=prep.page_id,
                                    document_id=doc_id,
                                    project_id=project_id,
                                    batch_id=batch_id,
                                    original_filename=orig_filename,
                                    cluster_name=cluster_name,
                                    effective_text=effective_text,
                                    regions_json=regions_str,
                                    width=prep.width,
                                    height=prep.height,
                                )
                            else:
                                rec = self.exp_extractor.extract_samagra(
                                    sequence_code=seq_key,
                                    page_id=prep.page_id,
                                    document_id=doc_id,
                                    project_id=project_id,
                                    batch_id=batch_id,
                                    original_filename=orig_filename,
                                    cluster_name=cluster_name,
                                    effective_text=effective_text,
                                    regions_json=regions_str,
                                    width=prep.width,
                                    height=prep.height,
                                )
                            insert_structured_extraction_record(conn, rec)
                    except Exception as exc:
                        logger.warning("Experimental extractor skipped on page %s: %s", prep.page_id, exc)

            if max_page_num > 0:
                conn.execute(
                    "UPDATE processing_jobs SET current_page = ?, updated_at = ? WHERE id = ?",
                    (max_page_num, ts_page, job_id),
                )

        return flags_acc, needs_review, texts

    def _consume_prepared_job(self, prep_job: _PreparedJob) -> None:
        job = prep_job.job
        job_id = job["id"]
        doc_id = job["document_id"]
        project_id = job["project_id"]
        batch_id = job["batch_id"]
        total_pages = prep_job.total_pages
        page_q: queue.Queue = prep_job.pages_iter

        db_queue: queue.Queue[list[tuple[_PreparedPage, OcrResult]] | None] = queue.Queue(maxsize=4)
        doc_quality_flags: set[str] = set()
        needs_review = False
        combined_texts: list[str] = []
        writer_errors: list[Exception] = []

        def consumer_db_writer() -> None:
            try:
                while True:
                    batch_items = db_queue.get()
                    if batch_items is None:
                        break
                    fl, nr, txts = self._persist_page_batch(job, batch_items)
                    doc_quality_flags.update(fl)
                    nonlocal needs_review
                    if nr:
                        needs_review = True
                    combined_texts.extend(txts)
            except Exception as exc:
                writer_errors.append(exc)

        db_thread = threading.Thread(target=consumer_db_writer, daemon=True)
        db_thread.start()

        total_pages = 0
        pending_db_batch: list[tuple[_PreparedPage, OcrResult]] = []
        try:
            while True:
                item = page_q.get()
                if item is None:
                    break
                if isinstance(item, Exception):
                    raise item
                if self._stop_event.is_set():
                    break

                total_pages += 1
                ocr_out = self.ocr_service.recognize_image(
                    item.pre_img, embedded_text=item.rendered.embedded_text
                )
                item.pre_img = None

                pending_db_batch.append((item, ocr_out))
                if len(pending_db_batch) >= 4:
                    db_queue.put(pending_db_batch)
                    pending_db_batch = []

            if pending_db_batch:
                db_queue.put(pending_db_batch)
        finally:
            db_queue.put(None)
            db_thread.join(timeout=30.0)

        if writer_errors:
            raise writer_errors[0]
        if self._stop_event.is_set():
            return

        ts_done = utc_now()
        full_doc_text = "\n".join(combined_texts)
        if job.get("doc_type_locked"):
            doc_type = str(job.get("pre_doc_type") or "other")
            doc_type_conf = 1.0
        else:
            doc_type, doc_type_conf = classify_document(full_doc_text, job["original_filename"])

        with db_session(cfg=self.cfg) as conn:
            conn.execute(
                "UPDATE processing_jobs SET status = 'OCR_COMPLETED', updated_at = ? WHERE id = ?",
                (ts_done, job_id),
            )
            conn.execute(
                "UPDATE documents SET status = 'OCR_COMPLETED', updated_at = ? WHERE id = ?",
                (ts_done, doc_id),
            )
            manual_cname = (job.get("manual_cluster_name") or "").strip()
            if manual_cname:
                attach_manual_cluster_for_document(conn, project_id, doc_id, manual_cname)

            if self.cfg.enable_clustering:
                compute_document_associations(conn, project_id, doc_id)
                remaining_in_proj = conn.execute(
                    "SELECT COUNT(*) FROM processing_jobs WHERE project_id = ? AND id != ? AND status IN ('IMPORTED', 'QUEUED', 'PROCESSING')",
                    (project_id, job_id),
                ).fetchone()[0]
                if remaining_in_proj == 0:
                    rebuild_project_clusters(conn, project_id)

            reconcile_cluster_aadhar_roles(conn, project_id=project_id)

            conn.execute(
                "UPDATE processing_jobs SET status = 'INDEXED', updated_at = ? WHERE id = ?",
                (ts_done, job_id),
            )
            assign_next_sequences_for_document(conn, project_id, batch_id, doc_id)
            conn.execute(
                """
                UPDATE documents
                SET status = 'COMPLETED', doc_type = ?, doc_type_confidence = ?,
                    needs_review = ?, quality_flags = ?, processed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    doc_type,
                    doc_type_conf,
                    1 if needs_review else 0,
                    json.dumps(sorted(doc_quality_flags)),
                    ts_done,
                    ts_done,
                    doc_id,
                ),
            )
            conn.execute(
                """
                UPDATE processing_jobs
                SET status = 'COMPLETED', finished_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (ts_done, ts_done, job_id),
            )
            conn.execute("UPDATE batches SET updated_at = ? WHERE id = ?", (ts_done, batch_id))
            conn.execute("UPDATE projects SET updated_at = ? WHERE id = ?", (ts_done, project_id))

        self._append_job_log(job_id, "COMPLETED", f"Indexed {total_pages} page(s)")
