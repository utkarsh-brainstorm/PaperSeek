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
from backend.models.schemas import ExperimentalRunRequest, SqlQueryRequest
from backend.services.experimental_classifier import ExperimentalClassifierService
from backend.services.experimental_extractor import ExperimentalExtractorService
from backend.services.structured_db_inserter import (
    insert_structured_extraction_record,
    make_page_sequence_key,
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
    aadhar_rows = 0
    samagra_members = 0
    json_records: list[dict[str, Any]] = []

    with db_session() as conn:
        rows = conn.execute(
            f"""
            SELECT
                pg.id AS page_id, pg.document_id, pg.project_id, pg.batch_id,
                pg.page_number, pg.width, pg.height, pg.sequence_code, pg.doc_type,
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

            pred_label = ""
            if payload.run_classifier and cls_svc.is_available():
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
                        effective_text=r["effective_text"],
                        regions_json=r["regions_json"],
                        width=int(r["width"] or 0),
                        height=int(r["height"] or 0),
                    )
                    st = insert_structured_extraction_record(conn, rec)
                    samagra_members += st["samagra_members_upserted"]
                    json_records.append(rec)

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
        "aadhar_records_upserted": aadhar_rows,
        "samagra_members_upserted": samagra_members,
    }
