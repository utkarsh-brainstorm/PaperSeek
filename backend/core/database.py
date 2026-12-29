from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from backend.core.config import Settings, settings as default_settings

SCHEMA_VERSION = 7


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_connection(db_path: Path | None = None, cfg: Settings = default_settings) -> sqlite3.Connection:
    path = db_path or cfg.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None, cfg: Settings = default_settings) -> Iterator[sqlite3.Connection]:
    conn = get_connection(db_path, cfg)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


_MIGRATION_V1 = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    folder_name TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    folder_name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_id, folder_name)
);

CREATE INDEX IF NOT EXISTS idx_batches_project_id ON batches(project_id);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_ext TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    file_hash TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 0,
    doc_type TEXT NOT NULL DEFAULT 'other',
    doc_type_confidence REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'IMPORTED',
    error_message TEXT NOT NULL DEFAULT '',
    needs_review INTEGER NOT NULL DEFAULT 0,
    quality_flags TEXT NOT NULL DEFAULT '[]',
    imported_at TEXT NOT NULL,
    processed_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_documents_project_batch ON documents(project_id, batch_id);
CREATE INDEX IF NOT EXISTS idx_documents_hash ON documents(batch_id, file_hash);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status);
CREATE INDEX IF NOT EXISTS idx_documents_doc_type ON documents(doc_type);

CREATE TABLE IF NOT EXISTS pages (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    image_path TEXT NOT NULL,
    thumbnail_path TEXT NOT NULL,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    image_hash TEXT NOT NULL DEFAULT '',
    blur_score REAL NOT NULL DEFAULT 0.0,
    brightness_score REAL NOT NULL DEFAULT 0.0,
    quality_flags TEXT NOT NULL DEFAULT '[]',
    ocr_status TEXT NOT NULL DEFAULT 'PENDING',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(document_id, page_number)
);

CREATE INDEX IF NOT EXISTS idx_pages_document_id ON pages(document_id);
CREATE INDEX IF NOT EXISTS idx_pages_project_batch ON pages(project_id, batch_id);
CREATE INDEX IF NOT EXISTS idx_pages_image_hash ON pages(project_id, image_hash);

CREATE TABLE IF NOT EXISTS ocr_results (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL UNIQUE REFERENCES pages(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    original_text TEXT NOT NULL DEFAULT '',
    corrected_text TEXT DEFAULT NULL,
    normalized_text TEXT NOT NULL DEFAULT '',
    effective_text TEXT NOT NULL DEFAULT '',
    engine_name TEXT NOT NULL DEFAULT '',
    engine_version TEXT NOT NULL DEFAULT '',
    language_detected TEXT NOT NULL DEFAULT '',
    avg_confidence REAL NOT NULL DEFAULT 0.0,
    regions_json TEXT NOT NULL DEFAULT '[]',
    processed_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ocr_results_document_id ON ocr_results(document_id);
CREATE INDEX IF NOT EXISTS idx_ocr_results_project_batch ON ocr_results(project_id, batch_id);

CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    field_name TEXT NOT NULL,
    original_value TEXT NOT NULL,
    normalized_value TEXT NOT NULL,
    source_text TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.0,
    verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_entities_document_id ON entities(document_id);
CREATE INDEX IF NOT EXISTS idx_entities_page_id ON entities(page_id);
CREATE INDEX IF NOT EXISTS idx_entities_project_field ON entities(project_id, field_name, normalized_value);

CREATE TABLE IF NOT EXISTS document_associations (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    document_a_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    document_b_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    match_signals TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'candidate',
    needs_verification INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(document_a_id, document_b_id)
);

CREATE INDEX IF NOT EXISTS idx_associations_project_id ON document_associations(project_id);

CREATE TABLE IF NOT EXISTS processing_jobs (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'QUEUED',
    current_page INTEGER NOT NULL DEFAULT 0,
    total_pages INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT '',
    log_lines TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    started_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_jobs_status ON processing_jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_document_id ON processing_jobs(document_id);

CREATE TABLE IF NOT EXISTS application_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS pages_fts USING fts5(
    page_id UNINDEXED,
    document_id UNINDEXED,
    project_id UNINDEXED,
    batch_id UNINDEXED,
    doc_title,
    entities_text,
    content,
    tokenize='unicode61 remove_diacritics 0'
);
"""


_MIGRATION_V2 = """
CREATE TABLE IF NOT EXISTS student_clusters (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    cluster_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL DEFAULT '',
    admission_number TEXT NOT NULL DEFAULT '',
    father_name TEXT NOT NULL DEFAULT '',
    mother_name TEXT NOT NULL DEFAULT '',
    date_of_birth TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 0.0,
    needs_verification INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_clusters_project ON student_clusters(project_id);

CREATE TABLE IF NOT EXISTS cluster_members (
    id TEXT PRIMARY KEY,
    cluster_id TEXT NOT NULL REFERENCES student_clusters(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    match_signals TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL,
    UNIQUE(cluster_id, page_id)
);

CREATE INDEX IF NOT EXISTS idx_cluster_members_project ON cluster_members(project_id);
CREATE INDEX IF NOT EXISTS idx_cluster_members_page ON cluster_members(page_id);
"""


_MIGRATION_V5 = """
CREATE TABLE IF NOT EXISTS experimental_doc_predictions (
    sequence_code TEXT PRIMARY KEY,
    page_id TEXT NOT NULL UNIQUE REFERENCES pages(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL DEFAULT '',
    predicted_label TEXT NOT NULL,
    confidence_score REAL NOT NULL DEFAULT 0.0,
    probs_json TEXT NOT NULL DEFAULT '{}',
    model_version TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_exp_pred_doc ON experimental_doc_predictions(document_id);
CREATE INDEX IF NOT EXISTS idx_exp_pred_label ON experimental_doc_predictions(project_id, predicted_label);

CREATE TABLE IF NOT EXISTS extracted_aadhar_records (
    sequence_code TEXT PRIMARY KEY,
    page_id TEXT NOT NULL UNIQUE REFERENCES pages(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL DEFAULT '',
    cluster_name TEXT NOT NULL DEFAULT '',
    extracted_name TEXT NOT NULL DEFAULT '',
    dob TEXT NOT NULL DEFAULT '',
    gender TEXT NOT NULL DEFAULT '',
    aadhar_number TEXT NOT NULL DEFAULT '',
    name_similarity REAL NOT NULL DEFAULT 0.0,
    confidence_score REAL NOT NULL DEFAULT 0.0,
    is_outlier INTEGER NOT NULL DEFAULT 0,
    outlier_reason TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_aadhar_project_batch ON extracted_aadhar_records(project_id, batch_id);
CREATE INDEX IF NOT EXISTS idx_aadhar_number ON extracted_aadhar_records(aadhar_number);

CREATE TABLE IF NOT EXISTS extracted_samagra_members (
    id TEXT PRIMARY KEY,
    sequence_code TEXT NOT NULL,
    page_id TEXT NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    original_filename TEXT NOT NULL DEFAULT '',
    cluster_name TEXT NOT NULL DEFAULT '',
    family_id TEXT NOT NULL DEFAULT '',
    member_index INTEGER NOT NULL DEFAULT 0,
    member_name TEXT NOT NULL DEFAULT '',
    samagra_member_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'family_member',
    first_name_similarity REAL NOT NULL DEFAULT 0.0,
    full_name_similarity REAL NOT NULL DEFAULT 0.0,
    combined_similarity REAL NOT NULL DEFAULT 0.0,
    confidence_score REAL NOT NULL DEFAULT 0.0,
    raw_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(sequence_code, member_index)
);

CREATE INDEX IF NOT EXISTS idx_samagra_seq ON extracted_samagra_members(sequence_code);
CREATE INDEX IF NOT EXISTS idx_samagra_project_batch ON extracted_samagra_members(project_id, batch_id);
CREATE INDEX IF NOT EXISTS idx_samagra_role ON extracted_samagra_members(role);
"""


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def init_db(db_path: Path | None = None, cfg: Settings = default_settings) -> None:
    cfg.ensure_dirs()
    with db_session(db_path, cfg) as conn:
        # Ensure schema_migrations exists first
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL,
                description TEXT NOT NULL
            );
            """
        )
        row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        current_version = row["v"] if row and row["v"] is not None else 0

        if current_version < 1:
            conn.executescript(_MIGRATION_V1)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (1, utc_now(), "Initial PaperSeek schema with FTS5"),
            )

        if current_version < 2:
            _ensure_column(conn, "pages", "doc_type", "TEXT NOT NULL DEFAULT 'other'")
            _ensure_column(conn, "pages", "doc_type_confidence", "REAL NOT NULL DEFAULT 0.0")
            conn.executescript(_MIGRATION_V2)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (2, utc_now(), "Per-page doc_type and student_clusters tables"),
            )

        if current_version < 3:
            _ensure_column(conn, "documents", "manual_cluster_name", "TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (3, utc_now(), "Support manual_cluster_name from PaperSeek Android capture bundles"),
            )

        if current_version < 4:
            _ensure_column(conn, "documents", "source_timestamp", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(conn, "documents", "sequence_number", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(conn, "documents", "sequence_code", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(conn, "pages", "source_timestamp", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(conn, "pages", "sequence_number", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(conn, "pages", "sequence_code", "TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_project_seq ON documents(project_id, sequence_number)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_pages_project_seq ON pages(project_id, sequence_number)")

            from backend.services.sequence_service import backfill_all_missing_sequences

            backfill_all_missing_sequences(conn, cfg)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (4, utc_now(), "Chronological source timestamps and project-unique sequence codes"),
            )

        if current_version < 5:
            _ensure_column(conn, "documents", "experimental_doc_type", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(conn, "documents", "experimental_confidence", "REAL NOT NULL DEFAULT 0.0")
            _ensure_column(conn, "pages", "experimental_doc_type", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(conn, "pages", "experimental_confidence", "REAL NOT NULL DEFAULT 0.0")
            conn.executescript(_MIGRATION_V5)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (5, utc_now(), "Experimental doc classification and structured Aadhar/Samagra extraction tables"),
            )

        if current_version < 6:
            _ensure_column(conn, "documents", "doc_type_locked", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(conn, "documents", "doc_type_source", "TEXT NOT NULL DEFAULT 'auto'")
            _ensure_column(conn, "pages", "doc_type_locked", "INTEGER NOT NULL DEFAULT 0")
            _ensure_column(conn, "pages", "doc_type_source", "TEXT NOT NULL DEFAULT 'auto'")
            conn.executescript(
                """
                CREATE VIEW IF NOT EXISTS v_aadhar_report AS
                SELECT
                    a.sequence_code AS "Sequence ID",
                    p.name AS "Project",
                    b.name AS "Batch",
                    a.cluster_name AS "Cluster Name",
                    a.extracted_name AS "Student Name",
                    a.dob AS "DOB",
                    a.gender AS "Gender",
                    a.aadhar_number AS "Aadhaar Number",
                    ROUND(a.name_similarity, 1) AS "Name Match %",
                    ROUND(a.confidence_score, 1) AS "Confidence %",
                    CASE WHEN a.is_outlier = 1 THEN 'Yes' ELSE 'No' END AS "Outlier",
                    a.outlier_reason AS "Outlier Reason",
                    a.original_filename AS "Source File"
                FROM extracted_aadhar_records a
                JOIN projects p ON p.id = a.project_id
                JOIN batches b ON b.id = a.batch_id;

                CREATE VIEW IF NOT EXISTS v_samagra_report AS
                SELECT
                    s.sequence_code AS "Sequence ID",
                    p.name AS "Project",
                    b.name AS "Batch",
                    s.cluster_name AS "Cluster Name",
                    s.family_id AS "Samagra Family ID",
                    s.member_index AS "Member #",
                    s.member_name AS "Member Name",
                    s.samagra_member_id AS "Samagra Member ID",
                    CASE WHEN s.role = 'student' THEN 'Student' ELSE 'Family Member' END AS "Role",
                    ROUND(s.first_name_similarity, 1) AS "First Name Match %",
                    ROUND(s.combined_similarity, 1) AS "Combined Match %",
                    s.original_filename AS "Source File"
                FROM extracted_samagra_members s
                JOIN projects p ON p.id = s.project_id
                JOIN batches b ON b.id = s.batch_id;
                """
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (6, utc_now(), "Pre-labelled document lock flags and clean reporting views"),
            )

        if current_version < 7:
            _ensure_column(conn, "extracted_aadhar_records", "cluster_id", "TEXT NOT NULL DEFAULT ''")
            _ensure_column(conn, "extracted_aadhar_records", "person_role", "TEXT NOT NULL DEFAULT 'student'")
            _ensure_column(conn, "extracted_samagra_members", "cluster_id", "TEXT NOT NULL DEFAULT ''")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_aadhar_cluster ON extracted_aadhar_records(cluster_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_samagra_cluster ON extracted_samagra_members(cluster_id)")
            conn.executescript(
                """
                DROP VIEW IF EXISTS v_aadhar_report;
                CREATE VIEW v_aadhar_report AS
                SELECT
                    a.sequence_code AS "Sequence ID",
                    a.cluster_id AS "Cluster ID",
                    p.name AS "Project",
                    b.name AS "Batch",
                    a.cluster_name AS "Cluster Name",
                    CASE WHEN a.person_role = 'student' THEN 'Student' ELSE 'Parent / Family' END AS "Person Role",
                    a.extracted_name AS "Extracted Name",
                    a.dob AS "DOB",
                    a.gender AS "Gender",
                    a.aadhar_number AS "Aadhaar Number",
                    ROUND(a.name_similarity, 1) AS "Name Match %",
                    ROUND(a.confidence_score, 1) AS "Confidence %",
                    CASE WHEN a.is_outlier = 1 THEN 'Yes' ELSE 'No' END AS "Outlier",
                    a.outlier_reason AS "Outlier Reason",
                    a.original_filename AS "Source File"
                FROM extracted_aadhar_records a
                JOIN projects p ON p.id = a.project_id
                JOIN batches b ON b.id = a.batch_id;

                DROP VIEW IF EXISTS v_samagra_report;
                CREATE VIEW v_samagra_report AS
                SELECT
                    s.sequence_code AS "Sequence ID",
                    s.cluster_id AS "Cluster ID",
                    p.name AS "Project",
                    b.name AS "Batch",
                    s.cluster_name AS "Cluster Name",
                    s.family_id AS "Samagra Family ID",
                    s.member_index AS "Member #",
                    s.member_name AS "Member Name",
                    s.samagra_member_id AS "Samagra Member ID",
                    CASE WHEN s.role = 'student' THEN 'Student' ELSE 'Family Member' END AS "Role",
                    ROUND(s.first_name_similarity, 1) AS "First Name Match %",
                    ROUND(s.combined_similarity, 1) AS "Combined Match %",
                    s.original_filename AS "Source File"
                FROM extracted_samagra_members s
                JOIN projects p ON p.id = s.project_id
                JOIN batches b ON b.id = s.batch_id;
                """
            )
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description) VALUES (?, ?, ?)",
                (7, utc_now(), "Cluster ID assignment, parent vs student Aadhar roles, and updated report views"),
            )


def upsert_page_fts(conn: sqlite3.Connection, page_id: str) -> None:
    """Refresh FTS5 entry for a single page transactionally."""
    row = conn.execute(
        """
        SELECT
            p.id AS page_id,
            p.document_id,
            p.project_id,
            p.batch_id,
            d.original_filename AS doc_title,
            COALESCE(p.sequence_code, '') AS sequence_code,
            COALESCE(NULLIF(p.doc_type, 'other'), d.doc_type) AS doc_type,
            COALESCE(o.effective_text, '') AS effective_text,
            COALESCE(o.normalized_text, '') AS normalized_text
        FROM pages p
        JOIN documents d ON d.id = p.document_id
        LEFT JOIN ocr_results o ON o.page_id = p.id
        WHERE p.id = ?
        """,
        (page_id,),
    ).fetchone()

    conn.execute("DELETE FROM pages_fts WHERE page_id = ?", (page_id,))
    if not row:
        return

    ent_rows = conn.execute(
        "SELECT original_value, normalized_value FROM entities WHERE page_id = ?",
        (page_id,),
    ).fetchall()
    entities_text = " ".join(
        f"{r['original_value']} {r['normalized_value']}".strip() for r in ent_rows
    ).strip()

    doc_title = f"{row['doc_title']} {row['sequence_code']} {row['doc_type'].replace('_', ' ')}".strip()
    content = row["effective_text"]
    if row["normalized_text"] and row["normalized_text"] != row["effective_text"]:
        content = f"{content}\n{row['normalized_text']}".strip()

    conn.execute(
        """
        INSERT INTO pages_fts (page_id, document_id, project_id, batch_id, doc_title, entities_text, content)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["page_id"],
            row["document_id"],
            row["project_id"],
            row["batch_id"],
            doc_title,
            entities_text,
            content,
        ),
    )


def delete_page_fts(conn: sqlite3.Connection, page_id: str) -> None:
    conn.execute("DELETE FROM pages_fts WHERE page_id = ?", (page_id,))


def delete_document_fts(conn: sqlite3.Connection, document_id: str) -> None:
    conn.execute("DELETE FROM pages_fts WHERE document_id = ?", (document_id,))


def delete_batch_fts(conn: sqlite3.Connection, batch_id: str) -> None:
    conn.execute("DELETE FROM pages_fts WHERE batch_id = ?", (batch_id,))


def delete_project_fts(conn: sqlite3.Connection, project_id: str) -> None:
    conn.execute("DELETE FROM pages_fts WHERE project_id = ?", (project_id,))
