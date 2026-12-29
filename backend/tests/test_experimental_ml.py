from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.services.experimental_features import (
    DOC_CLASSES,
    DOC_FEAT_DIM,
    LINE_FEAT_DIM,
    compute_name_similarity_first_priority,
    featurize_document,
    featurize_ocr_line,
)


def test_experimental_features_and_name_similarity():
    v_aadhar = featurize_document(
        "Government of India Unique Identification Authority of India DOB: 05/06/2014 MALE 1234 5678 9012",
        "rahul_aadhar.jpg",
    )
    assert v_aadhar.shape == (DOC_FEAT_DIM,)
    assert v_aadhar.dtype == np.float32
    assert float(np.linalg.norm(v_aadhar)) > 0.0

    v_line = featurize_ocr_line(
        "Rahul Kumar Sharma",
        prev_text="Government of India",
        next_text="DOB: 12/08/2015",
        x0=0.1,
        y0=0.25,
        x1=0.6,
        y1=0.32,
        line_idx_norm=0.3,
    )
    assert v_line.shape == (LINE_FEAT_DIM,)
    assert v_line.dtype == np.float32

    # First-name priority: matching first name beats matching surname only
    same_first = compute_name_similarity_first_priority("Rahul Sharma", "Rahul Patel")
    same_last = compute_name_similarity_first_priority("Rahul Sharma", "Mohan Sharma")
    assert same_first["first_name_similarity"] >= 99.0
    assert same_first["combined_similarity"] > same_last["combined_similarity"]

    # Cross-script Devanagari vs English phonetic match
    hindi_match = compute_name_similarity_first_priority("Anshul Verma", "अंशुल वर्मा")
    assert hindi_match["first_name_similarity"] >= 80.0
    assert hindi_match["combined_similarity"] >= 80.0


def _setup_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_dir))
    from backend.core.config import settings

    settings.data_dir = data_dir.resolve()
    settings.ensure_dirs()

    from backend.main import create_app

    return create_app(), settings


def test_v5_schema_advanced_api_and_student_cluster_link(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    app, settings = _setup_app(tmp_path, monkeypatch)

    with TestClient(app) as client:
        # 1. Tables endpoint
        r_tables = client.get("/api/advanced/tables")
        assert r_tables.status_code == 200
        table_names = {t["name"] for t in r_tables.json()["tables"]}
        assert {
            "projects",
            "batches",
            "documents",
            "pages",
            "student_clusters",
            "cluster_members",
            "experimental_doc_predictions",
            "extracted_aadhar_records",
            "extracted_samagra_members",
        }.issubset(table_names)

        # 2. Schema endpoint
        r_schema = client.get("/api/advanced/tables/extracted_aadhar_records/schema")
        assert r_schema.status_code == 200
        cols = {c["name"] for c in r_schema.json()["columns"]}
        assert {"sequence_code", "extracted_name", "dob", "gender", "aadhar_number"}.issubset(cols)

        # 3. Read-only SQL enforcement
        r_ok = client.post("/api/advanced/query", json={"sql": "SELECT name FROM sqlite_master LIMIT 5", "limit": 10})
        assert r_ok.status_code == 200
        assert "columns" in r_ok.json()

        for bad_sql in [
            "DELETE FROM documents",
            "DROP TABLE documents",
            "SELECT 1; DROP TABLE projects",
            "INSERT INTO projects(id, name) VALUES ('x', 'y')",
        ]:
            r_bad = client.post("/api/advanced/query", json={"sql": bad_sql, "limit": 10})
            assert r_bad.status_code == 400

        # 4. CSV export
        r_csv = client.post("/api/advanced/query/export", json={"sql": "SELECT 1 AS a, 'hello' AS b", "limit": 10})
        assert r_csv.status_code == 200
        assert "text/csv" in r_csv.headers["content-type"]
        assert "a,b" in r_csv.text

        # 5. Settings toggles + ML info disclaimer
        r_set = client.patch(
            "/api/settings",
            json={"enable_experimental_classifier": True, "enable_experimental_extractor": True},
        )
        assert r_set.status_code == 200
        assert r_set.json()["enable_experimental_classifier"] is True
        assert r_set.json()["enable_experimental_extractor"] is True

        r_ml = client.get("/api/advanced/ml-info")
        assert r_ml.status_code == 200
        ml_payload = r_ml.json()
        assert "custom workflows in school document management" in ml_payload["disclaimer"]
        assert ml_payload["enabled_classifier"] is True
        assert ml_payload["enabled_extractor"] is True
        assert ml_payload["classifier_ready"] is False
        assert isinstance(ml_payload["classifier_meta"], dict)

        # 6. Insert sample project/batch/document/page/cluster and test student cluster link + ingest CLI
        from backend.core.database import db_session, utc_now

        proj_id = str(uuid.uuid4())
        batch_id = str(uuid.uuid4())
        doc_id = str(uuid.uuid4())
        page_id = str(uuid.uuid4())
        cluster_id = str(uuid.uuid4())
        now = utc_now()
        seq_code = "School_Batch1_00001"

        with db_session() as conn:
            conn.execute(
                "INSERT INTO projects(id, name, description, folder_name, created_at, updated_at) VALUES (?, ?, '', 'school', ?, ?)",
                (proj_id, "School", now, now),
            )
            conn.execute(
                "INSERT INTO batches(id, project_id, name, description, folder_name, created_at, updated_at) VALUES (?, ?, ?, '', 'batch1', ?, ?)",
                (batch_id, proj_id, "Batch1", now, now),
            )
            conn.execute(
                """
                INSERT INTO documents(
                    id, project_id, batch_id, original_filename, stored_filename, file_path,
                    file_ext, mime_type, file_size, file_hash, status, sequence_number,
                    sequence_code, imported_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '.jpg', 'image/jpeg', 100, 'abc', 'COMPLETED', 1, ?, ?, ?)
                """,
                (doc_id, proj_id, batch_id, "rahul_aadhar.jpg", "rahul_aadhar.jpg", "/tmp/rahul_aadhar.jpg", seq_code, now, now),
            )
            conn.execute(
                """
                INSERT INTO pages(
                    id, document_id, project_id, batch_id, page_number, image_path,
                    thumbnail_path, width, height, ocr_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, '/tmp/p1.jpg', '/tmp/t1.jpg', 100, 100, 'COMPLETED', ?, ?)
                """,
                (page_id, doc_id, proj_id, batch_id, now, now),
            )
            conn.execute(
                """
                INSERT INTO student_clusters(
                    id, project_id, cluster_name, normalized_name, created_at, updated_at
                ) VALUES (?, ?, 'Rahul Sharma', 'rahul sharma', ?, ?)
                """,
                (cluster_id, proj_id, now, now),
            )
            conn.execute(
                """
                INSERT INTO cluster_members(
                    id, cluster_id, project_id, document_id, page_id, match_signals, confidence, created_at
                ) VALUES (?, ?, ?, ?, ?, '["manual_cluster"]', 1.0, ?)
                """,
                (str(uuid.uuid4()), cluster_id, proj_id, doc_id, page_id, now),
            )

        r_doc = client.get(f"/api/documents/{doc_id}")
        assert r_doc.status_code == 200
        doc_json = r_doc.json()
        assert doc_json["student_cluster_id"] == cluster_id
        assert doc_json["student_cluster_name"] == "Rahul Sharma"

        page_id_2 = str(uuid.uuid4())
        with db_session() as conn:
            conn.execute(
                """
                INSERT INTO pages(
                    id, document_id, project_id, batch_id, page_number, image_path,
                    thumbnail_path, width, height, ocr_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 2, '/tmp/p2.jpg', '/tmp/t2.jpg', 100, 100, 'COMPLETED', ?, ?)
                """,
                (page_id_2, doc_id, proj_id, batch_id, now, now),
            )

        # 7. Test standalone structured JSON ingestion script into SQLite
        json_in = tmp_path / "structured_sample.json"
        json_in.write_text(
            json.dumps(
                [
                    {
                        "doc_type": "Aadhar",
                        "sequence_code": seq_code,
                        "page_id": page_id,
                        "document_id": doc_id,
                        "project_id": proj_id,
                        "batch_id": batch_id,
                        "original_filename": "rahul_aadhar.jpg",
                        "cluster_name": "Rahul Sharma",
                        "name": "Rahul Sharma",
                        "dob": "14/05/2014",
                        "gender": "Male",
                        "aadhar_number": "123456789012",
                        "name_similarity": 100.0,
                        "confidence_score": 96.5,
                        "is_outlier": 0,
                        "outlier_reason": "",
                    },
                    {
                        "doc_type": "Samagra",
                        "sequence_code": "School_Batch1_00002",
                        "page_id": page_id_2,
                        "document_id": doc_id,
                        "project_id": proj_id,
                        "batch_id": batch_id,
                        "original_filename": "rahul_samagra.jpg",
                        "cluster_name": "Rahul Sharma",
                        "family_id": "44556677",
                        "members": [
                            {
                                "member_index": 1,
                                "member_name": "Mahesh Sharma",
                                "samagra_member_id": "111222333",
                                "role": "family_member",
                                "first_name_similarity": 20.0,
                                "full_name_similarity": 60.0,
                                "combined_similarity": 32.0,
                                "model_score": 91.0,
                            },
                            {
                                "member_index": 2,
                                "member_name": "Rahul Sharma",
                                "samagra_member_id": "111222444",
                                "role": "student",
                                "first_name_similarity": 100.0,
                                "full_name_similarity": 100.0,
                                "combined_similarity": 100.0,
                                "model_score": 95.0,
                            },
                        ],
                    },
                ]
            ),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [sys.executable, "scripts/ingest_structured_json.py", str(json_in), "--data-dir", str(settings.data_dir)],
            capture_output=True,
            text=True,
            check=True,
        )
        assert "aadhar_upserted" in proc.stdout

        r_q1 = client.post(
            "/api/advanced/query",
            json={"sql": "SELECT sequence_code, extracted_name, aadhar_number FROM extracted_aadhar_records"},
        )
        assert r_q1.status_code == 200
        assert r_q1.json()["rows"] == [[seq_code, "Rahul Sharma", "123456789012"]]

        r_q2 = client.post(
            "/api/advanced/query",
            json={"sql": "SELECT member_name, role FROM extracted_samagra_members ORDER BY member_index"},
        )
        assert r_q2.status_code == 200
        assert r_q2.json()["rows"] == [["Mahesh Sharma", "family_member"], ["Rahul Sharma", "student"]]

        # 8. Cluster doc_checklist & Beginner Data Extraction presets + nested filter preview/CSV
        r_cl = client.get(f"/api/projects/{proj_id}/clusters")
        assert r_cl.status_code == 200
        cl_list = r_cl.json()["student_clusters"]
        assert len(cl_list) == 1
        assert "doc_checklist" in cl_list[0]
        assert cl_list[0]["doc_checklist"] == {"Aadhar": True, "TC": False, "Marksheet": False, "Samagra": False}

        r_pre = client.get("/api/advanced/data-extract/presets")
        assert r_pre.status_code == 200
        preset_ids = {p["id"] for p in r_pre.json()["presets"]}
        assert {"aadhar_records", "samagra_members", "student_checklist", "documents_summary"}.issubset(preset_ids)

        r_ext_prev = client.post(
            "/api/advanced/data-extract/preview",
            json={
                "preset": "aadhar_records",
                "project_id": proj_id,
                "columns": ["extracted_name", "aadhar_number"],
                "filter_groups": [
                    {
                        "_type": "group",
                        "id": "g1",
                        "joiner": "AND",
                        "items": [
                            {
                                "_type": "condition",
                                "id": "c1",
                                "joiner": "AND",
                                "field": "cluster_name",
                                "operator": "contains",
                                "value": "rahul",
                                "value2": "",
                                "rhs_type": "value",
                            }
                        ],
                    }
                ],
                "limit": 50,
            },
        )
        assert r_ext_prev.status_code == 200
        prev_json = r_ext_prev.json()
        assert prev_json["columns"] == ["Extracted Name (Aadhar)", "Aadhaar Number"]
        assert prev_json["rows"] == [["Rahul Sharma", "123456789012"]]

        r_ext_csv = client.post(
            "/api/advanced/data-extract/export",
            json={
                "preset": "aadhar_records",
                "project_id": proj_id,
                "columns": ["extracted_name", "aadhar_number"],
                "filter_groups": [],
                "limit": 50,
            },
        )
        assert r_ext_csv.status_code == 200
        assert "Extracted Name (Aadhar),Aadhaar Number" in r_ext_csv.text


def test_prelabeled_android_bundle_locks_classification_and_runs_extraction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    import zipfile
    from PIL import Image
    from backend.services.bundle_import import import_bundle_zip_to_batch
    from backend.core.database import db_session, utc_now

    app, settings = _setup_app(tmp_path, monkeypatch)

    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "AndroidTestProj", "description": ""}).json()
        b = client.post(f"/api/projects/{p['id']}/batches", json={"name": "MobileBatch", "description": ""}).json()

        img_a = tmp_path / "p1.jpg"
        Image.new("RGB", (200, 200), (255, 255, 255)).save(img_a, "JPEG")
        bundle_zip = tmp_path / "capture_bundle.zip"
        manifest = {
            "app": "paperseek-android",
            "mode": "manual_cluster",
            "clusters": [
                {
                    "name": "Amit Patel",
                    "pages": [
                        {
                            "file": "Amit Patel/page_001.jpg",
                            "timestamp_iso": "2026-12-29T10:00:00Z",
                            "verified_doc_type": "Aadhar",
                            "doc_type_locked": True,
                        }
                    ],
                }
            ],
        }
        with zipfile.ZipFile(bundle_zip, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
            zf.write(img_a, "Amit Patel/page_001.jpg")

        with db_session(cfg=settings) as conn:
            res = import_bundle_zip_to_batch(
                conn,
                project_id=p["id"],
                batch_id=b["id"],
                zip_path=bundle_zip,
                cfg=settings,
            )
            assert len(res) == 1
            doc_id = res[0].document_id
            assert doc_id
            doc = conn.execute("SELECT doc_type, experimental_doc_type, doc_type_locked, doc_type_source FROM documents WHERE id = ?", (doc_id,)).fetchone()
            assert doc["doc_type"] == "identity_document"
            assert doc["experimental_doc_type"] == "Aadhar"
            assert doc["doc_type_locked"] == 1
            assert doc["doc_type_source"] == "android_user"

            # Simulate completed OCR page + test manual /api/advanced/run-experimental respects lock
            page_id = str(uuid.uuid4())
            now = utc_now()
            conn.execute(
                """
                INSERT INTO pages(
                    id, document_id, project_id, batch_id, page_number, image_path,
                    thumbnail_path, width, height, ocr_status, doc_type, experimental_doc_type,
                    doc_type_locked, doc_type_source, sequence_number, sequence_code, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 1, '/tmp/p1.jpg', '/tmp/t1.jpg', 800, 1000, 'COMPLETED',
                          'identity_document', 'Aadhar', 1, 'android_user', 1, 'AndroidTestProj_MobileBatch_00001', ?, ?)
                """,
                (page_id, doc_id, p["id"], b["id"], now, now),
            )
            conn.execute(
                """
                INSERT INTO ocr_results(
                    id, page_id, document_id, project_id, batch_id, original_text,
                    normalized_text, effective_text, engine_name, engine_version,
                    language_detected, avg_confidence, regions_json, processed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'paddleocr', '3', 'en', 0.95, '[]', ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    page_id,
                    doc_id,
                    p["id"],
                    b["id"],
                    "Amit Patel\nDOB: 02/03/2013\nMale\n9876 5432 1098",
                    "amit patel 02/03/2013 male 9876 5432 1098",
                    "Amit Patel\nDOB: 02/03/2013\nMale\n9876 5432 1098",
                    now,
                    now,
                ),
            )

        # Even if classifier isn't triggered / forced, run-experimental skips locked docs during classification and runs Aadhar extractor!
        r_run = client.post(
            "/api/advanced/run-experimental",
            json={"project_id": p["id"], "run_classifier": False, "run_extractor": True},
        )
        assert r_run.status_code == 200
        rj = r_run.json()
        assert rj["skipped_prelabeled"] == 0
        assert rj["aadhar_records_upserted"] == 1

        r_q = client.post(
            "/api/advanced/query",
            json={"sql": "SELECT extracted_name, dob, gender, aadhar_number FROM extracted_aadhar_records"},
        )
        assert r_q.status_code == 200
        assert r_q.json()["rows"] == [["Amit Patel", "02/03/2013", "Male", "987654321098"]]


def test_multi_aadhar_80pct_firstname_threshold_checklist_and_doc_ref(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from backend.core.database import db_session, utc_now
    from backend.services.experimental_features import compute_name_similarity_first_priority
    from backend.services.structured_db_inserter import (
        insert_structured_extraction_record,
        reconcile_cluster_aadhar_roles,
    )

    # 1. Verify exact 80% first-name weight keeps parent with same surname well below student match
    parent_match = compute_name_similarity_first_priority("Rahul Sharma", "Mahesh Sharma")
    student_match = compute_name_similarity_first_priority("Rahul Sharma", "Rahul Verma")
    assert parent_match["combined_similarity"] < 65.0
    assert student_match["combined_similarity"] >= 80.0

    app, settings = _setup_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "MultiAadharProj", "description": ""}).json()
        b = client.post(f"/api/projects/{p['id']}/batches", json={"name": "BatchA", "description": ""}).json()
        pid, bid = p["id"], b["id"]
        now = utc_now()

        c_a, c_b = str(uuid.uuid4()), str(uuid.uuid4())
        d1, d2, d3 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
        pg1, pg2, pg3 = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())

        with db_session(cfg=settings) as conn:
            conn.execute(
                "INSERT INTO student_clusters(id, project_id, cluster_name, normalized_name, created_at, updated_at) VALUES (?, ?, 'Rahul Sharma', 'rahul sharma', ?, ?)",
                (c_a, pid, now, now),
            )
            conn.execute(
                "INSERT INTO student_clusters(id, project_id, cluster_name, normalized_name, created_at, updated_at) VALUES (?, ?, 'Priya Verma', 'priya verma', ?, ?)",
                (c_b, pid, now, now),
            )
            for did, pgid, cid, fname, seq in [
                (d1, pg1, c_a, "rahul_student.jpg", "MultiAadharProj_BatchA_00001"),
                (d2, pg2, c_a, "mahesh_parent.jpg", "MultiAadharProj_BatchA_00002"),
                (d3, pg3, c_b, "ramesh_parent_only.jpg", "MultiAadharProj_BatchA_00003"),
            ]:
                conn.execute(
                    """
                    INSERT INTO documents(
                        id, project_id, batch_id, original_filename, stored_filename, file_path,
                        file_ext, mime_type, file_size, file_hash, status, doc_type,
                        sequence_number, sequence_code, imported_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, '/tmp/x.jpg', '.jpg', 'image/jpeg', 100, ?, 'COMPLETED', 'identity_document', 1, ?, ?, ?)
                    """,
                    (did, pid, bid, fname, fname, did, seq, now, now),
                )
                conn.execute(
                    """
                    INSERT INTO pages(
                        id, document_id, project_id, batch_id, page_number, image_path,
                        thumbnail_path, width, height, ocr_status, doc_type,
                        sequence_number, sequence_code, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, 1, '/tmp/x.jpg', '/tmp/t.jpg', 100, 100, 'COMPLETED', 'identity_document', 1, ?, ?, ?)
                    """,
                    (pgid, did, pid, bid, seq, now, now),
                )
                conn.execute(
                    """
                    INSERT INTO cluster_members(id, cluster_id, project_id, document_id, page_id, match_signals, confidence, created_at)
                    VALUES (?, ?, ?, ?, ?, '["manual_cluster"]', 1.0, ?)
                    """,
                    (str(uuid.uuid4()), cid, pid, did, pgid, now),
                )

            # Insert all 3 Aadhar records (including parent Aadhars!)
            for seq, pgid, did, fname, cname, ename, ano in [
                ("MultiAadharProj_BatchA_00001", pg1, d1, "rahul_student.jpg", "Rahul Sharma", "Rahul Sharma", "111122223333"),
                ("MultiAadharProj_BatchA_00002", pg2, d2, "mahesh_parent.jpg", "Rahul Sharma", "Mahesh Sharma", "444455556666"),
                ("MultiAadharProj_BatchA_00003", pg3, d3, "ramesh_parent_only.jpg", "Priya Verma", "Ramesh Verma", "777788889999"),
            ]:
                insert_structured_extraction_record(
                    conn,
                    {
                        "doc_type": "Aadhar",
                        "sequence_code": seq,
                        "page_id": pgid,
                        "document_id": did,
                        "project_id": pid,
                        "batch_id": bid,
                        "original_filename": fname,
                        "cluster_name": cname,
                        "name": ename,
                        "dob": "01/01/2012",
                        "gender": "Male",
                        "aadhar_number": ano,
                        "name_similarity": compute_name_similarity_first_priority(cname, ename)["combined_similarity"],
                        "confidence_score": 95.0,
                    },
                )

            rec_stats = reconcile_cluster_aadhar_roles(conn, project_id=pid)
            assert rec_stats["student_aadhars"] == 1
            assert rec_stats["parent_or_family_aadhars"] == 2

            rows = conn.execute(
                "SELECT sequence_code, cluster_id, person_role FROM extracted_aadhar_records ORDER BY sequence_code"
            ).fetchall()
            assert [(r["sequence_code"], r["cluster_id"], r["person_role"]) for r in rows] == [
                ("MultiAadharProj_BatchA_00001", c_a, "student"),
                ("MultiAadharProj_BatchA_00002", c_a, "parent_or_family"),
                ("MultiAadharProj_BatchA_00003", c_b, "parent_or_family"),
            ]

        # Cluster A has student Aadhar -> Aadhar green; Cluster B has ONLY parent Aadhar -> Aadhar NOT green!
        cl_res = client.get(f"/api/projects/{pid}/clusters").json()["student_clusters"]
        by_id = {c["id"]: c for c in cl_res}
        assert by_id[c_a]["doc_checklist"]["Aadhar"] is True
        assert by_id[c_b]["doc_checklist"]["Aadhar"] is False

        # Resolve clickable doc refs for new-tab redirect
        r_ref = client.get("/api/advanced/resolve-doc-ref?ref=MultiAadharProj_BatchA_00002").json()
        assert r_ref["found"] is True
        assert r_ref["document_id"] == d2
        assert r_ref["page_number"] == 1
