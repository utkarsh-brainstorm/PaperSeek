from __future__ import annotations

import json
import sqlite3
import uuid

from rapidfuzz import fuzz

from backend.core.database import utc_now


def compute_document_associations(
    conn: sqlite3.Connection,
    project_id: str,
    document_id: str,
) -> list[dict]:
    """
    Generate multi-signal candidate associations within the same project.
    Never silently merges documents; ambiguous matches are flagged for verification.
    """
    my_entities = conn.execute(
        "SELECT field_name, normalized_value FROM entities WHERE document_id = ? AND project_id = ?",
        (document_id, project_id),
    ).fetchall()
    if not my_entities:
        return []

    my_by_field: dict[str, set[str]] = {}
    for row in my_entities:
        my_by_field.setdefault(row["field_name"], set()).add(row["normalized_value"])

    other_rows = conn.execute(
        """
        SELECT document_id, field_name, normalized_value
        FROM entities
        WHERE project_id = ? AND document_id != ?
        """,
        (project_id, document_id),
    ).fetchall()

    others: dict[str, dict[str, set[str]]] = {}
    for row in other_rows:
        others.setdefault(row["document_id"], {}).setdefault(row["field_name"], set()).add(
            row["normalized_value"]
        )

    created: list[dict] = []
    now = utc_now()

    for other_id, other_fields in others.items():
        score = 0.0
        signals: list[str] = []

        # Strong identifier: admission_number
        if my_by_field.get("admission_number") and other_fields.get("admission_number"):
            if my_by_field["admission_number"] & other_fields["admission_number"]:
                score += 0.55
                signals.append("admission_number")

        # Date of birth exact match
        if my_by_field.get("date_of_birth") and other_fields.get("date_of_birth"):
            if my_by_field["date_of_birth"] & other_fields["date_of_birth"]:
                score += 0.30
                signals.append("date_of_birth")

        # Phone number exact match
        if my_by_field.get("phone_number") and other_fields.get("phone_number"):
            if my_by_field["phone_number"] & other_fields["phone_number"]:
                score += 0.25
                signals.append("phone_number")

        # Student / person name fuzzy match
        my_names = my_by_field.get("student_name", set()) | my_by_field.get("person_name", set())
        other_names = other_fields.get("student_name", set()) | other_fields.get("person_name", set())
        if my_names and other_names:
            best_name_sim = max(
                fuzz.token_sort_ratio(a, b) for a in my_names for b in other_names
            )
            if best_name_sim >= 96:
                score += 0.30
                signals.append("student_name_exact")
            elif best_name_sim >= 82:
                score += 0.18
                signals.append("student_name_fuzzy")

        # Father name
        if my_by_field.get("father_name") and other_fields.get("father_name"):
            best_f = max(
                fuzz.token_sort_ratio(a, b)
                for a in my_by_field["father_name"]
                for b in other_fields["father_name"]
            )
            if best_f >= 92:
                score += 0.25
                signals.append("father_name")
            elif best_f >= 80:
                score += 0.15
                signals.append("father_name_fuzzy")

        # Mother name
        if my_by_field.get("mother_name") and other_fields.get("mother_name"):
            best_m = max(
                fuzz.token_sort_ratio(a, b)
                for a in my_by_field["mother_name"]
                for b in other_fields["mother_name"]
            )
            if best_m >= 90:
                score += 0.20
                signals.append("mother_name")

        # Address overlap
        if my_by_field.get("address") and other_fields.get("address"):
            best_addr = max(
                fuzz.token_set_ratio(a, b)
                for a in my_by_field["address"]
                for b in other_fields["address"]
            )
            if best_addr >= 75:
                score += 0.15
                signals.append("address")

        # Require multi-signal confirmation or admission_number + another signal
        if score >= 0.45 and (len(signals) >= 2 or "admission_number" in signals):
            conf = min(0.99, round(score, 2))
            needs_verif = 0 if (conf >= 0.85 and len(signals) >= 2) else 1
            doc_a, doc_b = sorted([document_id, other_id])
            assoc_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO document_associations
                    (id, project_id, document_a_id, document_b_id, match_signals, confidence, status, needs_verification, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 'candidate', ?, ?, ?)
                ON CONFLICT(document_a_id, document_b_id) DO UPDATE SET
                    match_signals = excluded.match_signals,
                    confidence = excluded.confidence,
                    needs_verification = excluded.needs_verification,
                    updated_at = excluded.updated_at
                """,
                (
                    assoc_id,
                    project_id,
                    doc_a,
                    doc_b,
                    json.dumps(signals),
                    conf,
                    needs_verif,
                    now,
                    now,
                ),
            )
            created.append(
                {
                    "document_a_id": doc_a,
                    "document_b_id": doc_b,
                    "signals": signals,
                    "confidence": conf,
                    "needs_verification": bool(needs_verif),
                }
            )

    return created
