from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from backend.core.config import settings
from backend.core.database import db_session, get_connection
from backend.models.schemas import DataExtractRequest, ExperimentalRunRequest, SqlQueryRequest
from backend.services.experimental_classifier import ExperimentalClassifierService
from backend.services.experimental_extractor import ExperimentalExtractorService
from backend.services.structured_db_inserter import (
    insert_structured_extraction_record,
    make_page_sequence_key,
    reconcile_cluster_aadhar_roles,
    upsert_experimental_classification,
)

router = APIRouter(prefix="/api/advanced", tags=["advanced"])

_DISALLOWED_SQL_RE = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|VACUUM|REINDEX|ANALYZE)\b",
    re.IGNORECASE,
)

WORKFLOW_DISCLAIMER = (
    "Experimental Document Classification & Structured Extraction features are designed "
    "for custom workflows in school document management, so users should not have high "
    "expectations from them."
)


def _open_readonly_conn() -> sqlite3.Connection:
    uri = f"file:{settings.db_path}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    return conn


def _validate_readonly_sql(sql: str) -> str:
    cleaned = sql.strip().rstrip(";").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="SQL query cannot be empty")
    if ";" in cleaned:
        raise HTTPException(status_code=400, detail="Execute one SQL statement at a time")
    first_word = cleaned.split(None, 1)[0].upper()
    if first_word not in ("SELECT", "WITH", "PRAGMA", "EXPLAIN"):
        raise HTTPException(
            status_code=400,
            detail="Only read-only queries (SELECT, WITH, PRAGMA, EXPLAIN) are allowed in Advanced Mode",
        )
    if _DISALLOWED_SQL_RE.search(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Write or DDL statements are blocked in Advanced Mode SQL explorer",
        )
    return cleaned


def _execute_readonly_query(sql: str, limit: int = 500) -> dict[str, Any]:
    stmt = _validate_readonly_sql(sql)
    conn = _open_readonly_conn()
    try:
        cur = conn.execute(stmt)
        cols = [d[0] for d in cur.description] if cur.description else []
        rows_raw = cur.fetchmany(limit + 1)
        truncated = len(rows_raw) > limit
        rows = [[r[c] if isinstance(r, sqlite3.Row) else r[i] for i, c in enumerate(cols)] for r in rows_raw[:limit]]
        return {
            "columns": cols,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "limit": limit,
        }
    except sqlite3.Error as exc:
        raise HTTPException(status_code=400, detail=f"SQLite error: {exc}")
    finally:
        conn.close()


@router.get("/tables")
def list_sqlite_tables() -> dict[str, Any]:
    conn = _open_readonly_conn()
    try:
        rows = conn.execute(
            """
            SELECT name, type, sql
            FROM sqlite_master
            WHERE type IN ('table', 'view')
              AND name NOT LIKE 'sqlite_%'
              AND name NOT LIKE 'pages_fts_%'
            ORDER BY type ASC, name ASC
            """
        ).fetchall()
        tables = []
        for r in rows:
            name = r["name"]
            try:
                cnt = conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            except Exception:
                cnt = None
            cols_rows = conn.execute(f'PRAGMA table_info("{name}")').fetchall()
            tables.append(
                {
                    "name": name,
                    "type": r["type"],
                    "row_count": cnt,
                    "column_count": len(cols_rows),
                    "columns": [
                        {
                            "cid": c["cid"],
                            "name": c["name"],
                            "type": c["type"],
                            "notnull": bool(c["notnull"]),
                            "pk": bool(c["pk"]),
                            "default": c["dflt_value"],
                        }
                        for c in cols_rows
                    ],
                    "create_sql": r["sql"] or "",
                }
            )
        return {
            "db_path": str(settings.db_path),
            "tables": tables,
            "disclaimer": WORKFLOW_DISCLAIMER,
        }
    finally:
        conn.close()


@router.get("/tables/{table_name}/schema")
def get_table_schema(table_name: str) -> dict[str, Any]:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table_name):
        raise HTTPException(status_code=400, detail="Invalid table name")
    conn = _open_readonly_conn()
    try:
        meta = conn.execute(
            "SELECT name, type, sql FROM sqlite_master WHERE name = ? AND type IN ('table', 'view')",
            (table_name,),
        ).fetchone()
        if not meta:
            raise HTTPException(status_code=404, detail="Table not found")
        cols = [dict(c) for c in conn.execute(f'PRAGMA table_info("{table_name}")').fetchall()]
        indexes = [dict(ix) for ix in conn.execute(f'PRAGMA index_list("{table_name}")').fetchall()]
        sample = _execute_readonly_query(f'SELECT * FROM "{table_name}"', limit=25)
        return {
            "name": meta["name"],
            "type": meta["type"],
            "create_sql": meta["sql"] or "",
            "columns": cols,
            "indexes": indexes,
            "preview": sample,
        }
    finally:
        conn.close()


@router.post("/query")
def run_custom_sql(payload: SqlQueryRequest) -> dict[str, Any]:
    return _execute_readonly_query(payload.sql, limit=payload.limit)


@router.post("/query/export")
def export_custom_sql_csv(payload: SqlQueryRequest):
    res = _execute_readonly_query(payload.sql, limit=max(payload.limit, 5000))
    buf = io.StringIO()
    writer = csv.writer(buf)
    if res["columns"]:
        writer.writerow(res["columns"])
    for row in res["rows"]:
        writer.writerow(row)
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="paperseek_query_export.csv"'},
    )


@router.get("/ml-info")
def get_experimental_ml_info() -> dict[str, Any]:
    cls_svc = ExperimentalClassifierService(settings)
    ext_svc = ExperimentalExtractorService(settings)
    exp_dir = settings.experimental_models_dir

    training_report: dict[str, Any] = {}
    rep_path = exp_dir / "training_report.json"
    if not rep_path.exists():
        alt = settings.root_dir / "ml_pipeline" / "reports" / "training_report.json"
        if alt.exists():
            rep_path = alt
    if rep_path.exists():
        try:
            training_report = json.loads(rep_path.read_text(encoding="utf-8"))
        except Exception:
            training_report = {}

    with db_session() as conn:
        pred_counts = {
            r["predicted_label"]: r["c"]
            for r in conn.execute(
                "SELECT predicted_label, COUNT(*) AS c FROM experimental_doc_predictions GROUP BY predicted_label"
            ).fetchall()
        }
        aadhar_cnt = conn.execute("SELECT COUNT(*) FROM extracted_aadhar_records").fetchone()[0]
        samagra_cnt = conn.execute("SELECT COUNT(*) FROM extracted_samagra_members").fetchone()[0]
        samagra_students = conn.execute(
            "SELECT COUNT(*) FROM extracted_samagra_members WHERE role = 'student'"
        ).fetchone()[0]

    return {
        "disclaimer": WORKFLOW_DISCLAIMER,
        "enabled_classifier": bool(settings.enable_experimental_classifier),
        "enabled_extractor": bool(settings.enable_experimental_extractor),
        "experimental_models_dir": str(exp_dir),
        "classifier_ready": cls_svc.is_available(),
        "extractor_ready": ext_svc.is_available(),
        "classifier_meta": cls_svc.get_metadata(),
        "extractor_meta": ext_svc.get_metadata(),
        "training_report": training_report,
        "db_stats": {
            "experimental_predictions_by_label": pred_counts,
            "extracted_aadhar_records": aadhar_cnt,
            "extracted_samagra_members": samagra_cnt,
            "extracted_samagra_students": samagra_students,
        },
    }


@router.post("/run-experimental")
def run_experimental_pipeline(payload: ExperimentalRunRequest, request: Request) -> dict[str, Any]:
    """
    Run CPU-based experimental 4-class classification and/or structured Aadhar/Samagra extraction
    over existing indexed pages (selected project/batch or all completed pages).
    """
    cls_svc = ExperimentalClassifierService(settings)
    ext_svc = ExperimentalExtractorService(settings)

    if payload.run_classifier and not cls_svc.is_available():
        raise HTTPException(
            status_code=400,
            detail="Experimental classifier ONNX model not found in experimental_models_dir yet. Train models first.",
        )

    clauses = ["o.effective_text IS NOT NULL", "TRIM(o.effective_text) != ''"]
    params: list[Any] = []
    if payload.project_id:
        clauses.append("pg.project_id = ?")
        params.append(payload.project_id)
    if payload.batch_id:
        clauses.append("pg.batch_id = ?")
        params.append(payload.batch_id)

    where_sql = " AND ".join(clauses)
    classified = 0
    skipped_prelabeled = 0
    aadhar_rows = 0
    samagra_members = 0
    json_records: list[dict[str, Any]] = []

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT
                pg.id AS page_id, pg.document_id, pg.project_id, pg.batch_id,
                pg.page_number, pg.width, pg.height, pg.sequence_code, pg.doc_type,
                COALESCE(pg.experimental_doc_type, d.experimental_doc_type, '') AS experimental_doc_type,
                COALESCE(NULLIF(pg.doc_type_locked, 0), d.doc_type_locked, 0) AS doc_type_locked,
                d.original_filename, d.manual_cluster_name,
                o.effective_text, o.regions_json,
                (
                    SELECT sc.cluster_name
                    FROM cluster_members cm
                    JOIN student_clusters sc ON sc.id = cm.cluster_id
                    WHERE cm.page_id = pg.id
                    ORDER BY cm.confidence DESC LIMIT 1
                ) AS linked_cluster_name
            FROM pages pg
            JOIN documents d ON d.id = pg.document_id
            JOIN ocr_results o ON o.page_id = pg.id
            WHERE {where_sql}
            ORDER BY pg.project_id, pg.sequence_number, pg.page_number
            """,
            tuple(params),
        ).fetchall()

        for r in rows:
            seq_key = make_page_sequence_key(
                r["sequence_code"], r["original_filename"], r["page_number"], r["page_id"]
            )
            cluster_name = (r["linked_cluster_name"] or r["manual_cluster_name"] or "").strip()
            cid_row = conn.execute(
                """
                SELECT sc.id FROM cluster_members cm
                JOIN student_clusters sc ON sc.id = cm.cluster_id
                WHERE cm.page_id = ? OR cm.document_id = ?
                ORDER BY cm.confidence DESC LIMIT 1
                """,
                (r["page_id"], r["document_id"]),
            ).fetchone()
            cluster_id = cid_row["id"] if cid_row else ""
            is_locked = bool(r["doc_type_locked"])

            pred_label = ""
            if is_locked:
                # Real user-verified label from Android capture: never re-classify even on manual click
                pred_label = (r["experimental_doc_type"] or "").strip()
                if payload.run_classifier:
                    skipped_prelabeled += 1
            elif payload.run_classifier and cls_svc.is_available():
                pred = cls_svc.predict(r["effective_text"], filename=r["original_filename"])
                if pred is not None:
                    upsert_experimental_classification(
                        conn,
                        sequence_code=seq_key,
                        page_id=r["page_id"],
                        document_id=r["document_id"],
                        project_id=r["project_id"],
                        batch_id=r["batch_id"],
                        original_filename=r["original_filename"],
                        prediction=pred,
                    )
                    pred_label = pred.predicted_label
                    classified += 1

            if payload.run_extractor:
                # Only extract for Aadhar & Samagra document types
                eff_type = pred_label
                if not eff_type:
                    core_dt = (r["doc_type"] or "").lower()
                    if core_dt == "identity_document":
                        eff_type = "Aadhar"
                    elif core_dt == "samagra_id":
                        eff_type = "Samagra"

                if eff_type == "Aadhar":
                    rec = ext_svc.extract_aadhar(
                        sequence_code=seq_key,
                        page_id=r["page_id"],
                        document_id=r["document_id"],
                        project_id=r["project_id"],
                        batch_id=r["batch_id"],
                        original_filename=r["original_filename"],
                        cluster_name=cluster_name,
                        cluster_id=cluster_id,
                        effective_text=r["effective_text"],
                        regions_json=r["regions_json"],
                        width=int(r["width"] or 0),
                        height=int(r["height"] or 0),
                    )
                    st = insert_structured_extraction_record(conn, rec)
                    aadhar_rows += st["aadhar_upserted"]
                    json_records.append(rec)
                elif eff_type == "Samagra":
                    rec = ext_svc.extract_samagra(
                        sequence_code=seq_key,
                        page_id=r["page_id"],
                        document_id=r["document_id"],
                        project_id=r["project_id"],
                        batch_id=r["batch_id"],
                        original_filename=r["original_filename"],
                        cluster_name=cluster_name,
                        cluster_id=cluster_id,
                        effective_text=r["effective_text"],
                        regions_json=r["regions_json"],
                        width=int(r["width"] or 0),
                        height=int(r["height"] or 0),
                    )
                    st = insert_structured_extraction_record(conn, rec)
                    samagra_members += st["samagra_members_upserted"]
                    json_records.append(rec)

        # Reconcile multi-Aadhar clusters: keep best matching student >= threshold as 'student', others 'parent_or_family'
        reconcile_cluster_aadhar_roles(conn, project_id=payload.project_id)

    # Save structured JSON artifact locally for audit/re-ingestion
    if json_records:
        out_dir = settings.cache_dir / "experimental_extractions"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "latest_structured_output.json").write_text(
            json.dumps(json_records, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    return {
        "processed_pages": len(rows),
        "classified": classified,
        "skipped_prelabeled": skipped_prelabeled,
        "aadhar_records_upserted": aadhar_rows,
        "samagra_members_upserted": samagra_members,
    }


# ---------------------------------------------------------------------------
# Beginner-Friendly Data Extraction Visual Query Builder Endpoints
# ---------------------------------------------------------------------------

_TYPE_OPERATORS: dict[str, list[str]] = {
    "text": ["contains", "equals", "starts with", "ends with", "not contains", "not equals", "is empty", "is not empty"],
    "number": ["equals", "greater than", "less than", "greater or equal", "less or equal", "not equals", "between", "is empty", "is not empty"],
}


def _col(key: str, label: str, sql_expr: str, col_type: str = "text", default_selected: bool = True) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "sql_expr": sql_expr,
        "type": col_type,
        "operators": _TYPE_OPERATORS.get(col_type, _TYPE_OPERATORS["text"]),
        "default_selected": default_selected,
    }


_EXTRACT_PRESETS: dict[str, dict[str, Any]] = {
    "aadhar_records": {
        "id": "aadhar_records",
        "label": "Aadhar Card Records",
        "description": "Clean student Aadhar details (Student Name, DOB, Gender, Aadhaar Number) linked by Sequence ID.",
        "from_sql": (
            "FROM extracted_aadhar_records r "
            "JOIN projects p ON p.id = r.project_id "
            "JOIN batches b ON b.id = r.batch_id"
        ),
        "project_col": "r.project_id",
        "batch_col": "r.batch_id",
        "default_order": "r.sequence_code ASC",
        "columns": [
            _col("sequence_code", "Sequence ID", "r.sequence_code", "text", True),
            _col("cluster_id", "Cluster ID", "r.cluster_id", "text", True),
            _col("project_name", "Project", "p.name", "text", False),
            _col("batch_name", "Import Batch", "b.name", "text", False),
            _col("cluster_name", "Cluster Name", "r.cluster_name", "text", True),
            _col("person_role", "Person Role", "CASE WHEN r.person_role = 'student' THEN 'Student' ELSE 'Parent / Family' END", "text", True),
            _col("extracted_name", "Extracted Name (Aadhar)", "r.extracted_name", "text", True),
            _col("dob", "Date of Birth", "r.dob", "text", True),
            _col("gender", "Gender", "r.gender", "text", True),
            _col("aadhar_number", "Aadhaar Number", "r.aadhar_number", "text", True),
            _col("name_similarity", "Name Match %", "ROUND(r.name_similarity, 1)", "number", True),
            _col("confidence_score", "Confidence %", "ROUND(r.confidence_score, 1)", "number", False),
            _col("is_outlier", "Outlier Flag", "r.is_outlier", "number", True),
            _col("outlier_reason", "Outlier Note", "r.outlier_reason", "text", True),
            _col("original_filename", "Source File", "r.original_filename", "text", False),
        ],
    },
    "samagra_members": {
        "id": "samagra_members",
        "label": "Samagra Students & Family",
        "description": "Samagra Family IDs and members with automatic student vs family member detection.",
        "from_sql": (
            "FROM extracted_samagra_members r "
            "JOIN projects p ON p.id = r.project_id "
            "JOIN batches b ON b.id = r.batch_id"
        ),
        "project_col": "r.project_id",
        "batch_col": "r.batch_id",
        "default_order": "r.sequence_code ASC, r.member_index ASC",
        "columns": [
            _col("sequence_code", "Sequence ID", "r.sequence_code", "text", True),
            _col("cluster_id", "Cluster ID", "r.cluster_id", "text", True),
            _col("project_name", "Project", "p.name", "text", False),
            _col("batch_name", "Import Batch", "b.name", "text", False),
            _col("cluster_name", "Cluster Name", "r.cluster_name", "text", True),
            _col("family_id", "Samagra Family ID", "r.family_id", "text", True),
            _col("member_name", "Member Name", "r.member_name", "text", True),
            _col("samagra_member_id", "Samagra Member ID", "r.samagra_member_id", "text", True),
            _col("role", "Role", "CASE WHEN r.role = 'student' THEN 'Student' ELSE 'Family Member' END", "text", True),
            _col("first_name_similarity", "First Name Match %", "ROUND(r.first_name_similarity, 1)", "number", True),
            _col("combined_similarity", "Combined Match %", "ROUND(r.combined_similarity, 1)", "number", False),
            _col("original_filename", "Source File", "r.original_filename", "text", False),
        ],
    },
    "student_checklist": {
        "id": "student_checklist",
        "label": "Student Document Checklist",
        "description": "One row per student cluster showing whether student Aadhar (name matched), TC, Marksheet, and Samagra are present.",
        "from_sql": (
            "FROM student_clusters sc "
            "JOIN projects p ON p.id = sc.project_id "
            "LEFT JOIN cluster_members cm ON cm.cluster_id = sc.id "
            "LEFT JOIN pages pg ON pg.id = cm.page_id "
            "LEFT JOIN extracted_aadhar_records ear ON ear.page_id = pg.id"
        ),
        "group_by_sql": "GROUP BY sc.id, p.name, sc.cluster_name, sc.admission_number, sc.date_of_birth",
        "project_col": "sc.project_id",
        "batch_col": "pg.batch_id",
        "default_order": "sc.cluster_name ASC",
        "columns": [
            _col("cluster_id", "Cluster ID", "sc.id", "text", False),
            _col("cluster_name", "Student Cluster", "sc.cluster_name", "text", True),
            _col("project_name", "Project", "p.name", "text", True),
            _col("admission_number", "Admission No", "sc.admission_number", "text", True),
            _col("date_of_birth", "DOB", "sc.date_of_birth", "text", True),
            _col(
                "has_aadhar",
                "Aadhar",
                "CASE WHEN MAX(CASE WHEN ear.sequence_code IS NOT NULL THEN (CASE WHEN ear.person_role = 'student' THEN 1 ELSE 0 END) ELSE (CASE WHEN LOWER(COALESCE(pg.experimental_doc_type,''))='aadhar' OR pg.doc_type='identity_document' THEN 1 ELSE 0 END) END)=1 THEN 'Yes' ELSE 'Missing' END",
                "text",
                True,
            ),
            _col(
                "has_tc",
                "TC",
                "CASE WHEN MAX(CASE WHEN LOWER(COALESCE(pg.experimental_doc_type,''))='tc' OR pg.doc_type='transfer_certificate' THEN 1 ELSE 0 END)=1 THEN 'Yes' ELSE 'Missing' END",
                "text",
                True,
            ),
            _col(
                "has_marksheet",
                "Marksheet",
                "CASE WHEN MAX(CASE WHEN LOWER(COALESCE(pg.experimental_doc_type,''))='marksheet' OR pg.doc_type='marksheet' THEN 1 ELSE 0 END)=1 THEN 'Yes' ELSE 'Missing' END",
                "text",
                True,
            ),
            _col(
                "has_samagra",
                "Samagra",
                "CASE WHEN MAX(CASE WHEN LOWER(COALESCE(pg.experimental_doc_type,''))='samagra' OR pg.doc_type='samagra_id' THEN 1 ELSE 0 END)=1 THEN 'Yes' ELSE 'Missing' END",
                "text",
                True,
            ),
            _col("page_count", "Total Pages", "COUNT(DISTINCT cm.page_id)", "number", True),
        ],
    },
    "documents_summary": {
        "id": "documents_summary",
        "label": "Documents & Classification",
        "description": "All imported documents with cluster assignment, verified/ML document type, and status.",
        "from_sql": (
            "FROM documents d "
            "JOIN projects p ON p.id = d.project_id "
            "JOIN batches b ON b.id = d.batch_id"
        ),
        "project_col": "d.project_id",
        "batch_col": "d.batch_id",
        "default_order": "d.sequence_number ASC, d.original_filename ASC",
        "columns": [
            _col("sequence_code", "Sequence ID", "d.sequence_code", "text", True),
            _col("project_name", "Project", "p.name", "text", False),
            _col("batch_name", "Import Batch", "b.name", "text", True),
            _col("manual_cluster_name", "Cluster Name", "d.manual_cluster_name", "text", True),
            _col("original_filename", "Document Name", "d.original_filename", "text", True),
            _col("doc_label", "Document Type", "COALESCE(NULLIF(d.experimental_doc_type, ''), d.doc_type)", "text", True),
            _col("confidence", "Confidence %", "ROUND(CASE WHEN d.experimental_confidence > 0 THEN d.experimental_confidence ELSE d.doc_type_confidence * 100 END, 1)", "number", True),
            _col("doc_type_source", "Label Source", "d.doc_type_source", "text", True),
            _col("page_count", "Pages", "d.page_count", "number", True),
            _col("status", "Status", "d.status", "text", True),
        ],
    },
}


def _compile_visual_group(
    group: dict[str, Any],
    col_map: dict[str, dict[str, Any]],
    params: list[Any],
    depth: int = 0,
) -> str:
    if depth > 6:
        return ""
    items = group.get("items") or []
    parts: list[str] = []
    for item in items:
        if item.get("_type") == "group":
            sub = _compile_visual_group(item, col_map, params, depth + 1)
            if sub:
                parts.append(f"({sub})")
            continue
        field_key = str(item.get("field") or "")
        col_meta = col_map.get(field_key)
        if not col_meta:
            continue
        expr = col_meta["sql_expr"]
        op = str(item.get("operator") or "").strip().lower()
        val1 = str(item.get("value") if item.get("value") is not None else "")
        val2 = str(item.get("value2") if item.get("value2") is not None else "")
        rhs_type = str(item.get("rhs_type") or "value")

        if op == "is empty":
            parts.append(f"({expr} IS NULL OR CAST({expr} AS TEXT) = '')")
        elif op == "is not empty":
            parts.append(f"({expr} IS NOT NULL AND CAST({expr} AS TEXT) != '')")
        elif rhs_type == "column" and val1 in col_map:
            rhs_expr = col_map[val1]["sql_expr"]
            if op == "contains":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) LIKE '%' || LOWER(CAST({rhs_expr} AS TEXT)) || '%'")
            elif op == "not contains":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) NOT LIKE '%' || LOWER(CAST({rhs_expr} AS TEXT)) || '%'")
            elif op == "starts with":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) LIKE LOWER(CAST({rhs_expr} AS TEXT)) || '%'")
            elif op == "ends with":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) LIKE '%' || LOWER(CAST({rhs_expr} AS TEXT))")
            elif op == "not equals":
                parts.append(f"{expr} != {rhs_expr}")
            elif op == "greater than":
                parts.append(f"{expr} > {rhs_expr}")
            elif op == "less than":
                parts.append(f"{expr} < {rhs_expr}")
            elif op == "greater or equal":
                parts.append(f"{expr} >= {rhs_expr}")
            elif op == "less or equal":
                parts.append(f"{expr} <= {rhs_expr}")
            else:
                parts.append(f"{expr} = {rhs_expr}")
        else:
            is_num = col_meta["type"] == "number"
            if op == "between":
                try:
                    p1 = float(val1) if is_num else val1
                    p2 = float(val2) if is_num else val2
                except ValueError:
                    p1, p2 = val1, val2
                parts.append(f"{expr} BETWEEN ? AND ?")
                params.extend([p1, p2])
            elif op == "contains":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) LIKE ?")
                params.append(f"%{val1.lower()}%")
            elif op == "not contains":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) NOT LIKE ?")
                params.append(f"%{val1.lower()}%")
            elif op == "starts with":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) LIKE ?")
                params.append(f"{val1.lower()}%")
            elif op == "ends with":
                parts.append(f"LOWER(CAST({expr} AS TEXT)) LIKE ?")
                params.append(f"%{val1.lower()}")
            elif op in ("equals", "="):
                if is_num:
                    try:
                        params.append(float(val1))
                        parts.append(f"{expr} = ?")
                    except ValueError:
                        parts.append(f"CAST({expr} AS TEXT) = ?")
                        params.append(val1)
                else:
                    parts.append(f"LOWER(CAST({expr} AS TEXT)) = LOWER(?)")
                    params.append(val1)
            elif op in ("not equals", "!="):
                if is_num:
                    try:
                        params.append(float(val1))
                        parts.append(f"{expr} != ?")
                    except ValueError:
                        parts.append(f"CAST({expr} AS TEXT) != ?")
                        params.append(val1)
                else:
                    parts.append(f"LOWER(CAST({expr} AS TEXT)) != LOWER(?)")
                    params.append(val1)
            elif op in ("greater than", ">", "less than", "<", "greater or equal", ">=", "less or equal", "<="):
                sql_op = {"greater than": ">", "less than": "<", "greater or equal": ">=", "less or equal": "<="}.get(op, op)
                try:
                    params.append(float(val1) if is_num else val1)
                except ValueError:
                    params.append(val1)
                parts.append(f"{expr} {sql_op} ?")

    joiner = "OR" if str(group.get("joiner") or "").upper() == "OR" else "AND"
    return f" {joiner} ".join(parts)


def _execute_data_extract(payload: DataExtractRequest, limit_override: int | None = None) -> dict[str, Any]:
    preset = _EXTRACT_PRESETS.get(payload.preset)
    if not preset:
        raise HTTPException(status_code=400, detail="Unknown extraction dataset preset")

    col_map = {c["key"]: c for c in preset["columns"]}
    selected_keys = [k for k in payload.columns if k in col_map]
    if not selected_keys:
        selected_keys = [c["key"] for c in preset["columns"] if c["default_selected"]] or [c["key"] for c in preset["columns"]]

    all_select_parts = []
    for c in preset["columns"]:
        safe_alias = c["label"].replace('"', "")
        all_select_parts.append(f'{c["sql_expr"]} AS "{safe_alias}"')

    outer_parts = []
    headers: list[str] = []
    for k in selected_keys:
        c = col_map[k]
        safe_alias = c["label"].replace('"', "")
        outer_parts.append(f't."{safe_alias}"')
        headers.append(safe_alias)

    base_where: list[str] = []
    base_params: list[Any] = []
    if payload.project_id:
        base_where.append(f'{preset["project_col"]} = ?')
        base_params.append(payload.project_id)
    if payload.batch_id and preset.get("batch_col"):
        base_where.append(f'{preset["batch_col"]} = ?')
        base_params.append(payload.batch_id)

    base_sql = f"SELECT {', '.join(all_select_parts)} {preset['from_sql']}"
    if base_where:
        base_sql += f" WHERE {' AND '.join(base_where)}"
    if preset.get("group_by_sql"):
        base_sql += f" {preset['group_by_sql']}"

    # Wrap cleanly in subquery so filter builder & sorting work on ANY column while projecting selected columns
    alias_col_map = {
        c["key"]: {
            **c,
            "sql_expr": f't."{c["label"].replace(chr(34), "")}"',
        }
        for c in preset["columns"]
    }
    filter_params: list[Any] = []
    group_clauses: list[str] = []
    for grp in payload.filter_groups or []:
        compiled = _compile_visual_group(grp, alias_col_map, filter_params)
        if compiled:
            group_clauses.append(f"({compiled})")

    wrapped_sql = f"SELECT {', '.join(outer_parts)} FROM ({base_sql}) AS t"
    if group_clauses:
        wrapped_sql += f" WHERE {' OR '.join(group_clauses)}"

    sort_col_meta = col_map.get(payload.sort_col)
    if sort_col_meta:
        s_dir = "DESC" if str(payload.sort_dir).upper() == "DESC" else "ASC"
        s_label = sort_col_meta["label"].replace('"', "")
        wrapped_sql += f' ORDER BY t."{s_label}" {s_dir}'

    limit = int(limit_override or payload.limit or 500)
    wrapped_sql += f" LIMIT {limit + 1}"

    conn = _open_readonly_conn()
    try:
        cur = conn.execute(wrapped_sql, tuple(base_params + filter_params))
        raw_rows = cur.fetchmany(limit + 1)
        truncated = len(raw_rows) > limit
        rows = [[r[i] for i in range(len(headers))] for r in raw_rows[:limit]]
        return {
            "preset": payload.preset,
            "columns": headers,
            "column_keys": selected_keys,
            "rows": rows,
            "row_count": len(rows),
            "truncated": truncated,
            "generated_sql": wrapped_sql,
        }
    except sqlite3.Error as exc:
        raise HTTPException(status_code=400, detail=f"Extraction query error: {exc}")
    finally:
        conn.close()


@router.get("/resolve-doc-ref")
def resolve_document_reference(ref: str) -> dict[str, Any]:
    """Resolve a sequence_code, document_id, page_id, or original_filename from SQL/Data tables to open its document."""
    q = (ref or "").strip()
    if not q:
        return {"found": False}
    conn = _open_readonly_conn()
    try:
        # 1. Match page sequence_code or page_id
        pg = conn.execute(
            """
            SELECT pg.id AS page_id, pg.document_id, pg.page_number, d.original_filename
            FROM pages pg
            JOIN documents d ON d.id = pg.document_id
            WHERE pg.sequence_code = ? OR pg.id = ?
            LIMIT 1
            """,
            (q, q),
        ).fetchone()
        if pg:
            return {
                "found": True,
                "document_id": pg["document_id"],
                "page_number": int(pg["page_number"] or 1),
                "title": pg["original_filename"],
            }

        # 2. Match document sequence_code, document_id, or exact filename
        doc = conn.execute(
            """
            SELECT id AS document_id, original_filename
            FROM documents
            WHERE sequence_code = ? OR id = ? OR original_filename = ?
            LIMIT 1
            """,
            (q, q, q),
        ).fetchone()
        if doc:
            return {
                "found": True,
                "document_id": doc["document_id"],
                "page_number": 1,
                "title": doc["original_filename"],
            }
        return {"found": False}
    finally:
        conn.close()


@router.get("/data-extract/presets")
def get_data_extract_presets() -> dict[str, Any]:
    conn = _open_readonly_conn()
    try:
        projects = [
            dict(r)
            for r in conn.execute("SELECT id, name FROM projects ORDER BY name ASC").fetchall()
        ]
        batches = [
            dict(r)
            for r in conn.execute("SELECT id, project_id, name FROM batches ORDER BY name ASC").fetchall()
        ]
    finally:
        conn.close()

    presets_out = [
        {
            "id": p["id"],
            "label": p["label"],
            "description": p["description"],
            "columns": [
                {
                    "key": c["key"],
                    "label": c["label"],
                    "type": c["type"],
                    "operators": c["operators"],
                    "default_selected": c["default_selected"],
                }
                for c in p["columns"]
            ],
        }
        for p in _EXTRACT_PRESETS.values()
    ]
    return {"presets": presets_out, "projects": projects, "batches": batches}


@router.post("/data-extract/preview")
def preview_data_extract(payload: DataExtractRequest) -> dict[str, Any]:
    return _execute_data_extract(payload)


@router.post("/data-extract/export")
def export_data_extract_csv(payload: DataExtractRequest):
    res = _execute_data_extract(payload, limit_override=max(payload.limit, 5000))
    buf = io.StringIO()
    writer = csv.writer(buf)
    if res["columns"]:
        writer.writerow(res["columns"])
    for row in res["rows"]:
        writer.writerow(row)
    buf.seek(0)
    safe_name = re.sub(r"[^a-z0-9_]+", "_", payload.preset.lower())
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="paperseek_{safe_name}_report.csv"'},
    )
