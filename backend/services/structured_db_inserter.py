from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from backend.core.database import utc_now
from backend.services.experimental_classifier import ExperimentalClassPrediction


def make_page_sequence_key(
    sequence_code: str | None,
    original_filename: str,
    page_number: int,
    page_id: str,
) -> str:
    sc = (sequence_code or "").strip()
    if sc:
        return sc
    fn = (original_filename or "").strip()
    if fn:
        return f"{fn}#p{page_number}"
    return page_id


def upsert_experimental_classification(
    conn: sqlite3.Connection,
    *,
    sequence_code: str,
    page_id: str,
    document_id: str,
    project_id: str,
    batch_id: str,
    original_filename: str,
    prediction: ExperimentalClassPrediction,
) -> None:
    now = utc_now()
    conn.execute(
        """
        INSERT INTO experimental_doc_predictions (
            sequence_code, page_id, document_id, project_id, batch_id,
            original_filename, predicted_label, confidence_score, probs_json,
            model_version, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(sequence_code) DO UPDATE SET
            page_id = excluded.page_id,
            predicted_label = excluded.predicted_label,
            confidence_score = excluded.confidence_score,
            probs_json = excluded.probs_json,
            model_version = excluded.model_version,
            updated_at = excluded.updated_at
        """,
        (
            sequence_code,
            page_id,
            document_id,
            project_id,
            batch_id,
            original_filename,
            prediction.predicted_label,
            prediction.confidence_score,
            json.dumps(prediction.probs),
            prediction.model_version,
            now,
            now,
        ),
    )
    conn.execute(
        """
        UPDATE pages
        SET experimental_doc_type = ?, experimental_confidence = ?, updated_at = ?
        WHERE id = ?
        """,
        (prediction.predicted_label, prediction.confidence_score, now, page_id),
    )
    conn.execute(
        """
        UPDATE documents
        SET experimental_doc_type = ?, experimental_confidence = ?, updated_at = ?
        WHERE id = ?
        """,
        (prediction.predicted_label, prediction.confidence_score, now, document_id),
    )


def insert_structured_extraction_record(
    conn: sqlite3.Connection,
    record: dict[str, Any],
) -> dict[str, int]:
    """
    Process a single structured JSON/dictionary record produced by the extractor
    and insert/upsert into the SQLite structured tables using sequence_code as key.
    """
    now = utc_now()
    doc_type = record.get("doc_type")
    seq_key = str(record.get("sequence_code") or "").strip()
    if not seq_key:
        raise ValueError("Structured record must contain non-empty sequence_code primary key")

    if doc_type == "Aadhar":
        conn.execute(
            """
            INSERT INTO extracted_aadhar_records (
                sequence_code, page_id, document_id, project_id, batch_id,
                original_filename, cluster_name, extracted_name, dob, gender,
                aadhar_number, name_similarity, confidence_score, is_outlier,
                outlier_reason, raw_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sequence_code) DO UPDATE SET
                cluster_name = excluded.cluster_name,
                extracted_name = excluded.extracted_name,
                dob = excluded.dob,
                gender = excluded.gender,
                aadhar_number = excluded.aadhar_number,
                name_similarity = excluded.name_similarity,
                confidence_score = excluded.confidence_score,
                is_outlier = excluded.is_outlier,
                outlier_reason = excluded.outlier_reason,
                raw_json = excluded.raw_json,
                updated_at = excluded.updated_at
            """,
            (
                seq_key,
                record["page_id"],
                record["document_id"],
                record["project_id"],
                record["batch_id"],
                record.get("original_filename", ""),
                record.get("cluster_name", ""),
                record.get("name", ""),
                record.get("dob", ""),
                record.get("gender", ""),
                record.get("aadhar_number", ""),
                float(record.get("name_similarity", 0.0)),
                float(record.get("confidence_score", 0.0)),
                int(record.get("is_outlier", 0)),
                record.get("outlier_reason", ""),
                json.dumps(record, ensure_ascii=False),
                now,
                now,
            ),
        )
        return {"aadhar_upserted": 1, "samagra_members_upserted": 0}

    if doc_type == "Samagra":
        conn.execute("DELETE FROM extracted_samagra_members WHERE sequence_code = ?", (seq_key,))
        members = record.get("members") or []
        inserted = 0
        for idx, m in enumerate(members, start=1):
            conn.execute(
                """
                INSERT INTO extracted_samagra_members (
                    id, sequence_code, page_id, document_id, project_id, batch_id,
                    original_filename, cluster_name, family_id, member_index,
                    member_name, samagra_member_id, role, first_name_similarity,
                    full_name_similarity, combined_similarity, confidence_score,
                    raw_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    seq_key,
                    record["page_id"],
                    record["document_id"],
                    record["project_id"],
                    record["batch_id"],
                    record.get("original_filename", ""),
                    record.get("cluster_name", ""),
                    record.get("family_id", ""),
                    int(m.get("member_index", idx)),
                    str(m.get("member_name", "")),
                    str(m.get("samagra_member_id", "")),
                    str(m.get("role", "family_member")),
                    float(m.get("first_name_similarity", 0.0)),
                    float(m.get("full_name_similarity", 0.0)),
                    float(m.get("combined_similarity", 0.0)),
                    float(m.get("model_score", 0.0)),
                    json.dumps(m, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            inserted += 1
        return {"aadhar_upserted": 0, "samagra_members_upserted": inserted}

    return {"aadhar_upserted": 0, "samagra_members_upserted": 0}


def ingest_structured_json_file(conn: sqlite3.Connection, json_path: Path) -> dict[str, int]:
    """Process a JSON file containing one or a list of structured extraction records into SQLite."""
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    records = payload if isinstance(payload, list) else [payload]
    totals = {"aadhar_upserted": 0, "samagra_members_upserted": 0, "records_processed": 0}
    for rec in records:
        res = insert_structured_extraction_record(conn, rec)
        totals["aadhar_upserted"] += res["aadhar_upserted"]
        totals["samagra_members_upserted"] += res["samagra_members_upserted"]
        totals["records_processed"] += 1
    return totals
