from __future__ import annotations

import json
import sqlite3
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any

from backend.core.database import utc_now
from backend.services.experimental_classifier import ExperimentalClassPrediction
from backend.services.experimental_features import (
    STUDENT_AADHAR_SIM_THRESHOLD,
    compute_name_similarity_first_priority,
)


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


def _resolve_cluster_info(conn: sqlite3.Connection, record: dict[str, Any]) -> tuple[str, str]:
    cid = str(record.get("cluster_id") or "").strip()
    cname = str(record.get("cluster_name") or "").strip()
    if cid:
        if not cname:
            row = conn.execute("SELECT cluster_name FROM student_clusters WHERE id = ?", (cid,)).fetchone()
            if row:
                cname = row["cluster_name"]
        return cid, cname

    pid = str(record.get("page_id") or "").strip()
    did = str(record.get("document_id") or "").strip()
    proj_id = str(record.get("project_id") or "").strip()

    if pid:
        row = conn.execute(
            """
            SELECT sc.id, sc.cluster_name
            FROM cluster_members cm
            JOIN student_clusters sc ON sc.id = cm.cluster_id
            WHERE cm.page_id = ?
            ORDER BY cm.confidence DESC LIMIT 1
            """,
            (pid,),
        ).fetchone()
        if row:
            return row["id"], (cname or row["cluster_name"])
    if did:
        row = conn.execute(
            """
            SELECT sc.id, sc.cluster_name
            FROM cluster_members cm
            JOIN student_clusters sc ON sc.id = cm.cluster_id
            WHERE cm.document_id = ?
            ORDER BY cm.confidence DESC LIMIT 1
            """,
            (did,),
        ).fetchone()
        if row:
            return row["id"], (cname or row["cluster_name"])
    if proj_id and cname:
        row = conn.execute(
            "SELECT id, cluster_name FROM student_clusters WHERE project_id = ? AND normalized_name = ? LIMIT 1",
            (proj_id, cname.lower()),
        ).fetchone()
        if row:
            return row["id"], row["cluster_name"]
    return "", cname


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

    cluster_id, cluster_name = _resolve_cluster_info(conn, record)

    if doc_type == "Aadhar":
        name_sim = float(record.get("name_similarity", 0.0))
        person_role = str(record.get("person_role") or "").strip()
        if not person_role:
            person_role = (
                "student"
                if (not cluster_name or name_sim >= STUDENT_AADHAR_SIM_THRESHOLD)
                else "parent_or_family"
            )
        conn.execute(
            """
            INSERT INTO extracted_aadhar_records (
                sequence_code, page_id, document_id, project_id, batch_id,
                original_filename, cluster_id, cluster_name, person_role,
                extracted_name, dob, gender, aadhar_number,
                name_similarity, confidence_score, is_outlier,
                outlier_reason, raw_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(sequence_code) DO UPDATE SET
                cluster_id = excluded.cluster_id,
                cluster_name = excluded.cluster_name,
                person_role = excluded.person_role,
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
                cluster_id,
                cluster_name,
                person_role,
                record.get("name", ""),
                record.get("dob", ""),
                record.get("gender", ""),
                record.get("aadhar_number", ""),
                name_sim,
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
                    original_filename, cluster_id, cluster_name, family_id, member_index,
                    member_name, samagra_member_id, role, first_name_similarity,
                    full_name_similarity, combined_similarity, confidence_score,
                    raw_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    seq_key,
                    record["page_id"],
                    record["document_id"],
                    record["project_id"],
                    record["batch_id"],
                    record.get("original_filename", ""),
                    cluster_id,
                    cluster_name,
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


def reconcile_cluster_aadhar_roles(
    conn: sqlite3.Connection,
    *,
    project_id: str | None = None,
) -> dict[str, int]:
    """
    When a student cluster contains multiple Aadhar cards (student + parents/family),
    score every Aadhar against its cluster name (80% first-name weight, 20% full-name weight),
    assign the single highest match >= STUDENT_AADHAR_SIM_THRESHOLD as 'student', and mark
    all other Aadhars (or all of them if none clear the threshold) as 'parent_or_family'.
    Also assigns cluster_id onto both Aadhar and Samagra rows when cluster membership exists.
    """
    clauses = []
    params: list[Any] = []
    if project_id:
        clauses.append("a.project_id = ?")
        params.append(project_id)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    rows = conn.execute(
        f"""
        SELECT
            a.sequence_code, a.page_id, a.document_id, a.project_id,
            a.cluster_id, a.cluster_name, a.extracted_name, a.aadhar_number,
            a.confidence_score,
            (
                SELECT sc.id FROM cluster_members cm
                JOIN student_clusters sc ON sc.id = cm.cluster_id
                WHERE cm.page_id = a.page_id OR cm.document_id = a.document_id
                ORDER BY cm.confidence DESC LIMIT 1
            ) AS linked_cid,
            (
                SELECT sc.cluster_name FROM cluster_members cm
                JOIN student_clusters sc ON sc.id = cm.cluster_id
                WHERE cm.page_id = a.page_id OR cm.document_id = a.document_id
                ORDER BY cm.confidence DESC LIMIT 1
            ) AS linked_cname
        FROM extracted_aadhar_records a
        {where_sql}
        """,
        tuple(params),
    ).fetchall()

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        cid = (r["linked_cid"] or r["cluster_id"] or "").strip()
        cname = (r["linked_cname"] or r["cluster_name"] or "").strip()
        if not cid and cname:
            c_row = conn.execute(
                "SELECT id, cluster_name FROM student_clusters WHERE project_id = ? AND normalized_name = ? LIMIT 1",
                (r["project_id"], cname.lower()),
            ).fetchone()
            if c_row:
                cid = c_row["id"]
                cname = c_row["cluster_name"]

        ext_name = (r["extracted_name"] or "").strip()
        if cname and ext_name:
            sim = compute_name_similarity_first_priority(cname, ext_name)["combined_similarity"]
        else:
            sim = 0.0

        grp_key = cid if cid else f"{r['project_id']}::{cname.lower() or r['sequence_code']}"
        grouped[grp_key].append(
            {
                "sequence_code": r["sequence_code"],
                "cluster_id": cid,
                "cluster_name": cname,
                "extracted_name": ext_name,
                "aadhar_number": (r["aadhar_number"] or "").strip(),
                "confidence_score": float(r["confidence_score"] or 0.0),
                "sim": float(sim),
            }
        )

    now = utc_now()
    student_count = 0
    parent_count = 0
    for _gk, items in grouped.items():
        eligible = [it for it in items if (it["cluster_name"] and it["sim"] >= STUDENT_AADHAR_SIM_THRESHOLD) or not it["cluster_name"]]
        best_seq = None
        if eligible:
            eligible.sort(key=lambda x: (-x["sim"], -x["confidence_score"], x["sequence_code"]))
            best_seq = eligible[0]["sequence_code"]

        for it in items:
            if it["sequence_code"] == best_seq:
                role = "student"
                is_out = 0 if it["aadhar_number"] else 1
                reason = "" if it["aadhar_number"] else "Missing 12-digit Aadhaar number"
                student_count += 1
            else:
                role = "parent_or_family"
                is_out = 1
                if not it["aadhar_number"]:
                    reason = "Missing 12-digit Aadhaar number"
                elif it["cluster_name"] and it["sim"] < STUDENT_AADHAR_SIM_THRESHOLD:
                    reason = f"Parent / Family Aadhar ({it['sim']:.0f}% match vs {it['cluster_name']})"
                else:
                    reason = f"Secondary / Parent Aadhar in cluster ({it['sim']:.0f}% match)"
                parent_count += 1

            conn.execute(
                """
                UPDATE extracted_aadhar_records
                SET cluster_id = ?, cluster_name = ?, person_role = ?,
                    name_similarity = ?, is_outlier = ?, outlier_reason = ?, updated_at = ?
                WHERE sequence_code = ?
                """,
                (
                    it["cluster_id"],
                    it["cluster_name"],
                    role,
                    round(it["sim"], 2),
                    is_out,
                    reason,
                    now,
                    it["sequence_code"],
                ),
            )

    # Also backfill cluster_id on Samagra members where missing
    sam_where = "WHERE s.project_id = ?" if project_id else ""
    conn.execute(
        f"""
        UPDATE extracted_samagra_members AS s
        SET cluster_id = COALESCE(
            NULLIF((
                SELECT sc.id FROM cluster_members cm
                JOIN student_clusters sc ON sc.id = cm.cluster_id
                WHERE cm.page_id = s.page_id OR cm.document_id = s.document_id
                ORDER BY cm.confidence DESC LIMIT 1
            ), ''),
            s.cluster_id
        )
        {sam_where}
        """,
        tuple(params),
    )

    return {"student_aadhars": student_count, "parent_or_family_aadhars": parent_count}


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
