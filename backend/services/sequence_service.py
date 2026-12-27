from __future__ import annotations

import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pymupdf as fitz
from PIL import Image

from backend.core.config import Settings, settings as default_settings
from backend.core.database import utc_now

_EXIF_DT_ORIGINAL = 36867
_EXIF_DT_DIGITIZED = 36868
_EXIF_DT_MODIFY = 306
_EXIF_SUBSEC_ORIGINAL = 37521


def normalize_iso_utc(raw: str) -> str:
    """Normalize any ISO-8601 timestamp string into canonical lexicographically sortable UTC ISO-8601."""
    s = (raw or "").strip()
    if not s:
        return ""
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.astimezone()
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return raw.strip()


def _parse_exif_datetime(raw: str, subsec: str = "") -> str:
    clean = (raw or "").strip().strip("\x00")
    if not clean:
        return ""
    # Typical EXIF format: "2026:12:26 21:25:41"
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M:%S%z"):
        try:
            dt = datetime.strptime(clean, fmt)
            sub_digits = re.sub(r"[^0-9]", "", str(subsec or ""))[:6]
            if sub_digits:
                micro = int(sub_digits.ljust(6, "0"))
                dt = dt.replace(microsecond=micro)
            if dt.tzinfo is None:
                dt = dt.astimezone()
            return dt.astimezone(timezone.utc).isoformat()
        except Exception:
            continue
    return ""


def _parse_pdf_date(raw: str) -> str:
    """Parse PDF date metadata like 'D:20261226212541+05'30'' into UTC ISO-8601."""
    s = (raw or "").strip()
    if not s:
        return ""
    if s.startswith("D:"):
        s = s[2:]
    m = re.match(
        r"^(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?(?:([Zz])|([+-])(\d{2})'?(\d{2})?'?)?",
        s,
    )
    if not m:
        return ""
    try:
        year = int(m.group(1))
        month = int(m.group(2) or 1)
        day = int(m.group(3) or 1)
        hour = int(m.group(4) or 0)
        minute = int(m.group(5) or 0)
        sec = int(m.group(6) or 0)
        if m.group(7):
            tz = timezone.utc
        elif m.group(8) and m.group(9):
            sign = 1 if m.group(8) == "+" else -1
            oh = int(m.group(9))
            om = int(m.group(10) or 0)
            tz = timezone(sign * timedelta(hours=oh, minutes=om))
        else:
            tz = datetime.now().astimezone().tzinfo or timezone.utc
        dt = datetime(year, month, day, hour, minute, sec, tzinfo=tz)
        return dt.astimezone(timezone.utc).isoformat()
    except Exception:
        return ""


def extract_source_timestamp(file_path: Path, fallback_iso: str = "") -> str:
    """
    Determine reliable chronological source timestamp for an image or PDF:
    1. Images: EXIF DateTimeOriginal -> DateTimeDigitized -> DateTime
    2. PDFs: internal modDate -> creationDate
    3. Filesystem mtime (preserved across shutil.copy2)
    4. Provided fallback_iso or current UTC time
    """
    ext = file_path.suffix.lower()
    if file_path.exists():
        if ext in (".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp"):
            try:
                with Image.open(file_path) as im:
                    exif = im.getexif()
                    if exif:
                        subsec = str(exif.get(_EXIF_SUBSEC_ORIGINAL, "") or "")
                        for tag in (_EXIF_DT_ORIGINAL, _EXIF_DT_DIGITIZED, _EXIF_DT_MODIFY):
                            val = exif.get(tag)
                            if val:
                                parsed = _parse_exif_datetime(str(val), subsec if tag == _EXIF_DT_ORIGINAL else "")
                                if parsed:
                                    return parsed
            except Exception:
                pass
        elif ext == ".pdf":
            try:
                with fitz.open(file_path) as doc:
                    meta = doc.metadata or {}
                    for key in ("modDate", "creationDate"):
                        parsed = _parse_pdf_date(str(meta.get(key, "") or ""))
                        if parsed:
                            return parsed
            except Exception:
                pass

        try:
            st = file_path.stat()
            return datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
        except Exception:
            pass

    if fallback_iso:
        norm = normalize_iso_utc(fallback_iso)
        if norm:
            return norm
    return utc_now()


def format_seq_token(raw: str, fallback: str = "Item", max_len: int = 36) -> str:
    """Format a readable project/batch token for sequence IDs like Project_batchname_00001."""
    txt = unicodedata.normalize("NFC", (raw or "").strip())
    # Keep letters (Latin/Devanagari), digits, underscore, hyphen
    cleaned = re.sub(r"[^\w\u0900-\u097F-]+", "_", txt).strip("_")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        return fallback
    return cleaned[:max_len].strip("_") or fallback


def format_sequence_code(project_name: str, batch_name: str, sequence_number: int) -> str:
    p_tok = format_seq_token(project_name, "Project")
    b_tok = format_seq_token(batch_name, "Batch")
    return f"{p_tok}_{b_tok}_{sequence_number:05d}"


def assign_next_sequences_for_document(
    conn: sqlite3.Connection,
    project_id: str,
    batch_id: str,
    document_id: str,
) -> list[tuple[str, int, str]]:
    """
    Assign successive project-unique sequence numbers (`Project_batchname_00001`)
    to pages of `document_id` ordered by `page_number ASC`.
    Must be called inside an active SQLite write transaction.
    """
    meta = conn.execute(
        """
        SELECT p.name AS project_name, b.name AS batch_name,
               COALESCE(NULLIF(d.source_timestamp, ''), d.imported_at) AS doc_ts
        FROM documents d
        JOIN projects p ON p.id = d.project_id
        JOIN batches b ON b.id = d.batch_id
        WHERE d.id = ? AND d.project_id = ? AND d.batch_id = ?
        """,
        (document_id, project_id, batch_id),
    ).fetchone()
    if not meta:
        return []

    pages = conn.execute(
        """
        SELECT id, page_number, sequence_number, source_timestamp
        FROM pages
        WHERE document_id = ?
        ORDER BY page_number ASC
        """,
        (document_id,),
    ).fetchall()
    if not pages:
        return []

    # Check if already assigned valid nonzero sequences
    if all(int(pg["sequence_number"] or 0) > 0 for pg in pages):
        first_seq = int(pages[0]["sequence_number"])
        first_code = format_sequence_code(meta["project_name"], meta["batch_name"], first_seq)
        conn.execute(
            "UPDATE documents SET sequence_number = ?, sequence_code = ? WHERE id = ?",
            (first_seq, first_code, document_id),
        )
        return [(pg["id"], int(pg["sequence_number"]), first_code) for pg in pages]

    cur_max = conn.execute(
        "SELECT COALESCE(MAX(sequence_number), 0) FROM pages WHERE project_id = ?",
        (project_id,),
    ).fetchone()[0]
    next_seq = int(cur_max or 0)
    doc_ts = normalize_iso_utc(meta["doc_ts"]) or utc_now()

    assigned: list[tuple[str, int, str]] = []
    for pg in pages:
        existing_seq = int(pg["sequence_number"] or 0)
        if existing_seq > 0:
            seq_num = existing_seq
        else:
            next_seq += 1
            seq_num = next_seq
        seq_code = format_sequence_code(meta["project_name"], meta["batch_name"], seq_num)
        pg_ts = normalize_iso_utc(pg["source_timestamp"] or "") or doc_ts
        conn.execute(
            """
            UPDATE pages
            SET source_timestamp = ?, sequence_number = ?, sequence_code = ?
            WHERE id = ?
            """,
            (pg_ts, seq_num, seq_code, pg["id"]),
        )
        assigned.append((pg["id"], seq_num, seq_code))

    if assigned:
        first_seq = assigned[0][1]
        first_code = assigned[0][2]
        conn.execute(
            """
            UPDATE documents
            SET source_timestamp = COALESCE(NULLIF(source_timestamp, ''), ?),
                sequence_number = ?,
                sequence_code = ?
            WHERE id = ?
            """,
            (doc_ts, first_seq, first_code, document_id),
        )
    return assigned


def _resolve_doc_disk_path(rel_path: str, cfg: Settings) -> Path | None:
    if not rel_path:
        return None
    parts = [p for p in rel_path.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    candidate = cfg.data_dir.joinpath(*parts)
    return candidate if candidate.exists() else None


def resequence_project(
    conn: sqlite3.Connection,
    project_id: str,
    *,
    cfg: Settings = default_settings,
    only_missing: bool = False,
) -> dict[str, Any]:
    """
    Assign or rebuild project-unique sequence numbers (`Project_batchname_00001`)
    ordered chronologically by:
      1. Document image capture / modified timestamp or PDF modified date
      2. Page number within multi-page PDFs
      3. Import timestamp & deterministic tie-breakers
    """
    proj = conn.execute("SELECT id, name FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not proj:
        return {"updated_documents": 0, "updated_pages": 0}

    docs = conn.execute(
        """
        SELECT d.id, d.batch_id, d.file_path, d.original_filename, d.source_timestamp, d.imported_at,
               b.name AS batch_name
        FROM documents d
        JOIN batches b ON b.id = d.batch_id
        WHERE d.project_id = ?
        """,
        (project_id,),
    ).fetchall()

    # Ensure every document has an accurate source_timestamp inspected from disk if missing
    doc_ts_map: dict[str, str] = {}
    for d in docs:
        cur_ts = normalize_iso_utc(d["source_timestamp"] or "")
        if not cur_ts:
            disk_file = _resolve_doc_disk_path(d["file_path"], cfg)
            if disk_file is not None:
                cur_ts = extract_source_timestamp(disk_file, fallback_iso=d["imported_at"])
            else:
                cur_ts = normalize_iso_utc(d["imported_at"]) or utc_now()
            conn.execute(
                "UPDATE documents SET source_timestamp = ? WHERE id = ?",
                (cur_ts, d["id"]),
            )
        doc_ts_map[d["id"]] = cur_ts

    pages = conn.execute(
        """
        SELECT p.id, p.document_id, p.batch_id, p.page_number, p.source_timestamp,
               p.sequence_number, d.original_filename, d.imported_at, b.name AS batch_name
        FROM pages p
        JOIN documents d ON d.id = p.document_id
        JOIN batches b ON b.id = p.batch_id
        WHERE p.project_id = ?
        ORDER BY
            COALESCE(NULLIF(p.source_timestamp, ''), NULLIF(d.source_timestamp, ''), d.imported_at) ASC,
            p.page_number ASC,
            d.imported_at ASC,
            d.original_filename ASC,
            p.id ASC
        """,
        (project_id,),
    ).fetchall()

    # Re-sort in Python after filling doc_ts_map so newly backfilled timestamps dictate exact order
    sorted_pages = sorted(
        pages,
        key=lambda r: (
            normalize_iso_utc(r["source_timestamp"] or "") or doc_ts_map.get(r["document_id"], r["imported_at"]),
            int(r["page_number"] or 1),
            normalize_iso_utc(r["imported_at"] or ""),
            r["original_filename"],
            r["id"],
        ),
    )

    if only_missing:
        max_existing = conn.execute(
            "SELECT COALESCE(MAX(sequence_number), 0) FROM pages WHERE project_id = ?",
            (project_id,),
        ).fetchone()[0]
        seq = int(max_existing or 0)
    else:
        seq = 0

    first_doc_seq: dict[str, tuple[int, str]] = {}
    updated_pages = 0

    for pg in sorted_pages:
        existing_seq = int(pg["sequence_number"] or 0)
        if only_missing and existing_seq > 0:
            doc_id = pg["document_id"]
            if doc_id not in first_doc_seq:
                first_doc_seq[doc_id] = (
                    existing_seq,
                    format_sequence_code(proj["name"], pg["batch_name"], existing_seq),
                )
            continue

        seq += 1
        seq_code = format_sequence_code(proj["name"], pg["batch_name"], seq)
        pg_ts = (
            normalize_iso_utc(pg["source_timestamp"] or "")
            or doc_ts_map.get(pg["document_id"], "")
            or utc_now()
        )
        conn.execute(
            """
            UPDATE pages
            SET source_timestamp = ?, sequence_number = ?, sequence_code = ?
            WHERE id = ?
            """,
            (pg_ts, seq, seq_code, pg["id"]),
        )
        updated_pages += 1
        doc_id = pg["document_id"]
        if doc_id not in first_doc_seq:
            first_doc_seq[doc_id] = (seq, seq_code)

    updated_docs = 0
    # Also ensure documents without pages yet get queued/empty doc sequence metadata cleared cleanly
    for doc_id, (d_seq, d_code) in first_doc_seq.items():
        conn.execute(
            "UPDATE documents SET sequence_number = ?, sequence_code = ? WHERE id = ?",
            (d_seq, d_code, doc_id),
        )
        updated_docs += 1

    return {"updated_documents": updated_docs, "updated_pages": updated_pages, "max_sequence": seq}


def backfill_all_missing_sequences(
    conn: sqlite3.Connection,
    cfg: Settings = default_settings,
) -> dict[str, int]:
    """Inspect existing projects without sequences and assign chronological sequence codes."""
    rows = conn.execute("SELECT id FROM projects ORDER BY created_at ASC").fetchall()
    total_docs = 0
    total_pages = 0
    for pr in rows:
        has_missing = conn.execute(
            "SELECT 1 FROM pages WHERE project_id = ? AND (sequence_number <= 0 OR sequence_code = '') LIMIT 1",
            (pr["id"],),
        ).fetchone()
        has_doc_ts_missing = conn.execute(
            "SELECT 1 FROM documents WHERE project_id = ? AND source_timestamp = '' LIMIT 1",
            (pr["id"],),
        ).fetchone()
        if has_missing or has_doc_ts_missing:
            # If project has NO sequence numbers yet, rebuild cleanly from 00001 using timestamps!
            any_seq = conn.execute(
                "SELECT 1 FROM pages WHERE project_id = ? AND sequence_number > 0 LIMIT 1",
                (pr["id"],),
            ).fetchone()
            res = resequence_project(conn, pr["id"], cfg=cfg, only_missing=bool(any_seq))
            total_docs += res["updated_documents"]
            total_pages += res["updated_pages"]
    return {"updated_documents": total_docs, "updated_pages": total_pages}
