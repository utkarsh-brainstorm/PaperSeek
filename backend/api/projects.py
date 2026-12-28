from __future__ import annotations

import shutil
import uuid
import zipfile
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import FileResponse

from backend.core.config import settings
from backend.core.database import db_session, delete_project_fts, upsert_page_fts, utc_now
from backend.core.paths import make_slug, safe_join
from backend.models.schemas import ProjectCreate, ProjectOut, ProjectUpdate
from backend.services.clustering import get_project_clusters_data, rebuild_project_clusters
from backend.services.entity_extraction import classify_document, extract_entities
from backend.services.import_service import resolve_data_path
from backend.services.sequence_service import format_seq_token, resequence_project

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _row_to_project(row) -> ProjectOut:
    return ProjectOut(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        folder_name=row["folder_name"],
        batch_count=row["batch_count"],
        document_count=row["document_count"],
        page_count=row["page_count"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


@router.get("", response_model=list[ProjectOut])
def list_projects() -> list[ProjectOut]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT
                p.*,
                (SELECT COUNT(*) FROM batches b WHERE b.project_id = p.id) AS batch_count,
                (SELECT COUNT(*) FROM documents d WHERE d.project_id = p.id) AS document_count,
                (SELECT COUNT(*) FROM pages pg WHERE pg.project_id = p.id) AS page_count
            FROM projects p
            ORDER BY p.updated_at DESC, p.name ASC
            """
        ).fetchall()
        return [_row_to_project(r) for r in rows]


@router.post("", response_model=ProjectOut, status_code=201)
def create_project(payload: ProjectCreate) -> ProjectOut:
    project_id = str(uuid.uuid4())
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Project name cannot be empty")
    folder_name = make_slug(name, project_id)
    now = utc_now()

    proj_dir = safe_join(settings.projects_dir, folder_name)
    proj_dir.mkdir(parents=True, exist_ok=True)

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO projects (id, name, description, folder_name, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (project_id, name, payload.description.strip(), folder_name, now, now),
        )
        row = conn.execute(
            """
            SELECT p.*, 0 AS batch_count, 0 AS document_count, 0 AS page_count
            FROM projects p WHERE p.id = ?
            """,
            (project_id,),
        ).fetchone()
        return _row_to_project(row)


@router.get("/{project_id}", response_model=ProjectOut)
def get_project(project_id: str) -> ProjectOut:
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT
                p.*,
                (SELECT COUNT(*) FROM batches b WHERE b.project_id = p.id) AS batch_count,
                (SELECT COUNT(*) FROM documents d WHERE d.project_id = p.id) AS document_count,
                (SELECT COUNT(*) FROM pages pg WHERE pg.project_id = p.id) AS page_count
            FROM projects p
            WHERE p.id = ?
            """,
            (project_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Project not found")
        return _row_to_project(row)


@router.patch("/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, payload: ProjectUpdate) -> ProjectOut:
    with db_session() as conn:
        existing = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Project not found")

        new_name = payload.name.strip() if payload.name is not None else existing["name"]
        if not new_name:
            raise HTTPException(status_code=400, detail="Project name cannot be empty")
        new_desc = payload.description.strip() if payload.description is not None else existing["description"]
        now = utc_now()

        conn.execute(
            "UPDATE projects SET name = ?, description = ?, updated_at = ? WHERE id = ?",
            (new_name, new_desc, now, project_id),
        )
    return get_project(project_id)


@router.delete("/{project_id}")
def delete_project(project_id: str) -> dict:
    with db_session() as conn:
        existing = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Project not found")

        delete_project_fts(conn, project_id)
        conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

        # Move project folder to trash safely
        try:
            proj_dir = safe_join(settings.projects_dir, existing["folder_name"])
            if proj_dir.exists():
                trash_dest = settings.trash_dir / f"project_{existing['folder_name']}"
                if trash_dest.exists():
                    shutil.rmtree(trash_dest, ignore_errors=True)
                shutil.move(str(proj_dir), str(trash_dest))
        except Exception:
            pass

    return {"deleted": True, "project_id": project_id}


@router.get("/{project_id}/clusters")
def get_project_clusters(project_id: str, q: str = Query(default="")) -> dict:
    with db_session() as conn:
        proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        return get_project_clusters_data(conn, project_id, q=q)


@router.post("/{project_id}/clusters/rebuild")
def rebuild_clusters(project_id: str, reextract: bool = True) -> dict:
    """
    Re-run clean entity extraction (optional) and build student + document-type clusters
    for a project without needing to re-run OCR!
    """
    with db_session() as conn:
        proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

        if reextract:
            now = utc_now()
            page_rows = conn.execute(
                """
                SELECT p.id AS page_id, p.document_id, p.batch_id, d.original_filename,
                       COALESCE(o.effective_text, '') AS effective_text
                FROM pages p
                JOIN documents d ON d.id = p.document_id
                LEFT JOIN ocr_results o ON o.page_id = p.id
                WHERE p.project_id = ?
                """,
                (project_id,),
            ).fetchall()

            conn.execute("DELETE FROM entities WHERE project_id = ?", (project_id,))
            for pr in page_rows:
                txt = pr["effective_text"]
                p_dt, p_dc = classify_document(txt, pr["original_filename"])
                conn.execute(
                    "UPDATE pages SET doc_type = ?, doc_type_confidence = ?, updated_at = ? WHERE id = ?",
                    (p_dt, p_dc, now, pr["page_id"]),
                )
                for ent in extract_entities(txt):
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
                            pr["document_id"],
                            pr["page_id"],
                            project_id,
                            pr["batch_id"],
                            ent.field_name,
                            ent.original_value,
                            ent.normalized_value,
                            ent.source_text,
                            ent.confidence,
                            now,
                        ),
                    )

        summary = rebuild_project_clusters(conn, project_id)
        data = get_project_clusters_data(conn, project_id)
        data["summary"] = summary
        return data


@router.patch("/clusters/{cluster_id}/verify")
def verify_cluster(cluster_id: str, verified: bool = True) -> dict:
    with db_session() as conn:
        row = conn.execute("SELECT id FROM student_clusters WHERE id = ?", (cluster_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cluster not found")
        conn.execute(
            "UPDATE student_clusters SET needs_verification = ?, updated_at = ? WHERE id = ?",
            (0 if verified else 1, utc_now(), cluster_id),
        )
    return {"updated": True, "cluster_id": cluster_id, "verified": verified}


@router.post("/{project_id}/resequence")
def resequence_project_endpoint(project_id: str) -> dict:
    """Recompute chronological sequence numbers (`Project_batchname_00001`) across a project."""
    with db_session() as conn:
        proj = conn.execute("SELECT id FROM projects WHERE id = ?", (project_id,)).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")
        summary = resequence_project(conn, project_id, cfg=settings, only_missing=False)
        page_rows = conn.execute(
            "SELECT id FROM pages WHERE project_id = ?", (project_id,)
        ).fetchall()
        for pr in page_rows:
            upsert_page_fts(conn, pr["id"])
    return {"resequenced": True, "project_id": project_id, **summary}


@router.get("/{project_id}/clusters/download")
def download_project_clusters_zip(
    project_id: str,
    background_tasks: BackgroundTasks,
    mode: str = Query(default="students"),  # students | types | all
    cluster_id: str | None = Query(default=None),
    doc_type: str | None = Query(default=None),
):
    """
    Download formed clusters / document-type groups as a clean uncompressed ZIP (`ZIP_STORED`),
    organized studentwise and/or document-type-wise with readable sequence filenames.
    """
    with db_session() as conn:
        proj = conn.execute(
            "SELECT id, name FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
        if not proj:
            raise HTTPException(status_code=404, detail="Project not found")

        p_tok = format_seq_token(proj["name"], "Project", max_len=36)
        exports_dir = settings.cache_dir / "exports"
        exports_dir.mkdir(parents=True, exist_ok=True)

        entries: list[tuple[Path, str]] = []
        used_arcs: set[str] = set()

        def _add_entry(fp: Path, folder_path: str, seq_code: str, doc_label: str, doc_name: str, page_num: int) -> None:
            if not fp.exists():
                return
            ext = fp.suffix or ".jpg"
            seq_part = (seq_code or "").strip() or f"p{page_num:03d}"
            dt_tok = format_seq_token(doc_label, "document", max_len=28)
            fn_tok = format_seq_token(Path(doc_name).stem, "doc", max_len=28)
            base_fn = f"{seq_part}_{dt_tok}_{fn_tok}_p{page_num:03d}{ext}"
            arc = f"{folder_path}/{base_fn}" if folder_path else base_fn
            if arc in used_arcs:
                arc = f"{folder_path}/{seq_part}_{len(used_arcs) + 1:03d}_{dt_tok}_p{page_num:03d}{ext}" if folder_path else f"{seq_part}_{len(used_arcs) + 1:03d}_{base_fn}"
            used_arcs.add(arc)
            entries.append((fp, arc))

        if mode in ("students", "all") or cluster_id:
            if cluster_id:
                cl_rows = conn.execute(
                    "SELECT id, cluster_name FROM student_clusters WHERE id = ? AND project_id = ?",
                    (cluster_id, project_id),
                ).fetchall()
                if not cl_rows:
                    raise HTTPException(status_code=404, detail="Cluster not found")
            else:
                cl_rows = conn.execute(
                    "SELECT id, cluster_name FROM student_clusters WHERE project_id = ? ORDER BY cluster_name ASC",
                    (project_id,),
                ).fetchall()

            for cl in cl_rows:
                cl_folder = format_seq_token(cl["cluster_name"], "Student", max_len=48)
                prefix = cl_folder if cluster_id else f"Students/{cl_folder}"
                mems = conn.execute(
                    """
                    SELECT pg.image_path, pg.page_number, pg.sequence_code, pg.doc_type,
                           d.original_filename
                    FROM cluster_members cm
                    JOIN pages pg ON pg.id = cm.page_id
                    JOIN documents d ON d.id = cm.document_id
                    WHERE cm.cluster_id = ?
                    ORDER BY CASE WHEN pg.sequence_number > 0 THEN 0 ELSE 1 END ASC,
                             pg.sequence_number ASC, pg.page_number ASC
                    """,
                    (cl["id"],),
                ).fetchall()
                for m in mems:
                    fp = resolve_data_path(m["image_path"], settings)
                    _add_entry(
                        fp,
                        prefix,
                        m["sequence_code"] or "",
                        m["doc_type"] or "document",
                        m["original_filename"],
                        int(m["page_number"]),
                    )

        if mode in ("types", "all") or doc_type:
            clauses = ["pg.project_id = ?"]
            params: list[str] = [project_id]
            if doc_type:
                clauses.append("pg.doc_type = ?")
                params.append(doc_type)

            type_rows = conn.execute(
                f"""
                SELECT pg.image_path, pg.page_number, pg.sequence_code, pg.doc_type,
                       d.original_filename,
                       COALESCE(NULLIF(d.manual_cluster_name, ''), sc.cluster_name, '') AS student_name
                FROM pages pg
                JOIN documents d ON d.id = pg.document_id
                LEFT JOIN cluster_members cm ON cm.page_id = pg.id
                LEFT JOIN student_clusters sc ON sc.id = cm.cluster_id
                WHERE {" AND ".join(clauses)}
                ORDER BY pg.doc_type ASC,
                         CASE WHEN pg.sequence_number > 0 THEN 0 ELSE 1 END ASC,
                         pg.sequence_number ASC, pg.page_number ASC
                """,
                params,
            ).fetchall()

            for tr in type_rows:
                dt_folder = format_seq_token(tr["doc_type"] or "other", "other", max_len=40)
                prefix = dt_folder if doc_type else f"Document_Types/{dt_folder}"
                fp = resolve_data_path(tr["image_path"], settings)
                _add_entry(
                    fp,
                    prefix,
                    tr["sequence_code"] or "",
                    tr["student_name"] or tr["doc_type"] or "document",
                    tr["original_filename"],
                    int(tr["page_number"]),
                )

    if not entries:
        raise HTTPException(status_code=404, detail="No cluster images found to download")

    if cluster_id:
        dl_name = f"{p_tok}_{format_seq_token(cl_rows[0]['cluster_name'], 'Cluster', max_len=36)}.zip"
    elif doc_type:
        dl_name = f"{p_tok}_{format_seq_token(doc_type, 'DocType', max_len=36)}.zip"
    elif mode == "types":
        dl_name = f"{p_tok}_document_types_clusters.zip"
    elif mode == "all":
        dl_name = f"{p_tok}_all_clusters.zip"
    else:
        dl_name = f"{p_tok}_student_clusters.zip"

    zip_path = exports_dir / f"{uuid.uuid4().hex}_{dl_name}"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
        for src_fp, arc_name in entries:
            zf.write(src_fp, arcname=arc_name)

    background_tasks.add_task(lambda p=zip_path: p.unlink(missing_ok=True))
    return FileResponse(path=str(zip_path), media_type="application/zip", filename=dl_name)
