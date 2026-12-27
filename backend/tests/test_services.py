from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from backend.core.config import Settings
from backend.core.database import db_session, init_db
from backend.core.paths import PathSecurityError, safe_join, sanitize_filename
from backend.services.entity_extraction import classify_document, extract_entities
from backend.services.matching import compute_document_associations
from backend.services.preprocessing import preprocess_for_ocr
from backend.services.thumbnail_service import compute_dhash, generate_thumbnail
from sample_data.generate_samples import _create_page_image


def test_path_traversal_protection(tmp_path: Path):
    base = tmp_path / "projects"
    base.mkdir()
    ok_path = safe_join(base, "proj_1", "batch_1")
    assert ok_path.is_relative_to(base.resolve())

    try:
        safe_join(base, "..", "etc", "passwd")
        assert False, "Expected PathSecurityError"
    except PathSecurityError:
        pass

    assert sanitize_filename("../../evil<file>.pdf") == "evil_file_.pdf"


def test_entity_extraction_and_classification():
    text = """
    MUNICIPAL CORPORATION KANNOD / नगर पालिका कन्नौद
    BIRTH CERTIFICATE / जन्म प्रमाण पत्र
    Certificate No: BC-2012-88412
    Student Name: Rahul Sharma
    Father's Name: Mahesh Sharma
    Mother's Name: Sunita Sharma
    Date of Birth: 14/08/2012
    Admission No: ADM-2026-0142
    Phone: 9826101234
    Address: Ward 4, Station Road, Kannod
    """
    doc_type, conf = classify_document(text, "doc1.pdf")
    assert doc_type == "birth_certificate"
    assert conf > 0.7

    ents = extract_entities(text)
    by_field = {e.field_name: e.normalized_value for e in ents}
    assert by_field.get("student_name") == "rahul sharma"
    assert by_field.get("father_name") == "mahesh sharma"
    assert by_field.get("date_of_birth") == "2012-08-14"
    assert by_field.get("admission_number") == "adm-2026-0142"
    assert by_field.get("phone_number") == "9826101234"


def test_preprocessing_quality_and_thumbnails(tmp_path: Path):
    img_path = tmp_path / "sample.png"
    _create_page_image([("Sample Clear Document", "bold", 34)], rotate_deg=2.5).save(img_path)

    pre_bgr, metrics = preprocess_for_ocr(img_path, enable_enhancement=True)
    assert pre_bgr.shape[0] > 0
    assert "empty_page" not in metrics.quality_flags

    # Blank white image -> empty_page flag
    blank_path = tmp_path / "blank.png"
    cv2.imwrite(str(blank_path), np.full((400, 400, 3), 255, dtype=np.uint8))
    _, blank_metrics = preprocess_for_ocr(blank_path, enable_enhancement=True)
    assert "empty_page" in blank_metrics.quality_flags

    thumb_path = tmp_path / "thumb.webp"
    w, h = generate_thumbnail(img_path, thumb_path, width=320)
    assert thumb_path.exists()
    assert w == 1240 and h == 1754
    dh = compute_dhash(img_path)
    assert len(dh) == 16


def test_student_association_multi_signal(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data")
    init_db(cfg=cfg)
    with db_session(cfg=cfg) as conn:
        conn.execute(
            "INSERT INTO projects VALUES ('p1', 'P1', '', 'p1', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO batches VALUES ('b1', 'p1', 'B1', '', 'b1', '2026-01-01', '2026-01-01')"
        )
        for did in ("d1", "d2", "d3"):
            conn.execute(
                f"INSERT INTO documents (id, project_id, batch_id, original_filename, stored_filename, file_path, file_ext, mime_type, file_size, file_hash, imported_at, updated_at) "
                f"VALUES ('{did}', 'p1', 'b1', '{did}.pdf', '{did}.pdf', '{did}.pdf', '.pdf', 'application/pdf', 100, 'h_{did}', '2026-01-01', '2026-01-01')"
            )
            conn.execute(
                f"INSERT INTO pages (id, document_id, project_id, batch_id, page_number, image_path, thumbnail_path, created_at, updated_at) "
                f"VALUES ('pg_{did}', '{did}', 'p1', 'b1', 1, 'i.png', 't.webp', '2026-01-01', '2026-01-01')"
            )

        # d1 & d2 share student_name + father_name + DOB -> strong candidate association
        # d3 shares ONLY first/similar name -> must NOT silently associate!
        rows = [
            ("e1", "d1", "pg_d1", "student_name", "Rahul Sharma", "rahul sharma"),
            ("e2", "d1", "pg_d1", "father_name", "Mahesh Sharma", "mahesh sharma"),
            ("e3", "d1", "pg_d1", "date_of_birth", "14/08/2012", "2012-08-14"),
            ("e4", "d2", "pg_d2", "student_name", "Rahul Sharma", "rahul sharma"),
            ("e5", "d2", "pg_d2", "father_name", "Mahesh Sharma", "mahesh sharma"),
            ("e6", "d2", "pg_d2", "date_of_birth", "14/08/2012", "2012-08-14"),
            ("e7", "d3", "pg_d3", "student_name", "Rahul Sharma", "rahul sharma"),
            ("e8", "d3", "pg_d3", "father_name", "Dinesh Sharma", "dinesh sharma"),
        ]
        for eid, did, pid, fn, ov, nv in rows:
            conn.execute(
                "INSERT INTO entities VALUES (?, ?, ?, 'p1', 'b1', ?, ?, ?, '', 0.9, 0, '2026-01-01')",
                (eid, did, pid, fn, ov, nv),
            )

        assocs = compute_document_associations(conn, "p1", "d1")
        linked_docs = {a["document_a_id"] if a["document_b_id"] == "d1" else a["document_b_id"] for a in assocs}
        assert "d2" in linked_docs
        assert "d3" not in linked_docs


def test_hardware_detection_and_clustering_and_noise_filtering(tmp_path: Path):
    from backend.services.clustering import get_project_clusters_data, rebuild_project_clusters
    from backend.services.hardware import detect_hardware

    for mode in ("auto", "dedicated", "integrated", "cpu"):
        prof = detect_hardware(mode)
        assert prof.requested_mode == mode
        assert prof.resolved_tier in ("dedicated", "integrated", "cpu")
        assert prof.paddle_device in ("gpu:0", "cpu")

    # Verify noisy form lines are NOT captured as entities
    noisy_tc = """
    Shree Balaji Academy
    TRANSFER CERTIFICATE
    School Code : 50557
    TC No. : 0001679
    Admission No. :1576/17
    2.Father's/Guardian's NameRupeshAshapure.
    3. Mother's NameSunita Ashapure.
    6.Date of first admission in the School 01/07/2017.
    8.Class in which the pupil last studied (in figures) X
    9. School/Board Annual Examination last taken with result
    12. Month up to which the (Pupil has paid) school dues/paid 31/03/2026
    19. Reasons forleaving the School On Parents Request
    Class Teacher
    """
    ents = extract_entities(noisy_tc)
    vals_lower = [e.normalized_value for e in ents]
    assert not any("first admission" in v or "school dues" in v or "reasons" in v or "teacher" == v for v in vals_lower)
    assert any(e.field_name == "mother_name" and "sunita ashapure" in e.normalized_value for e in ents)
    assert any(e.field_name == "father_name" and "rupesh ashapure" in e.normalized_value for e in ents)
    assert any(e.field_name == "admission_number" and e.normalized_value == "1576/17" for e in ents)

    # Verify page-level student clustering across a multi-student PDF
    cfg = Settings(data_dir=tmp_path / "data_cl")
    init_db(cfg=cfg)
    with db_session(cfg=cfg) as conn:
        conn.execute("INSERT INTO projects VALUES ('p1', 'P1', '', 'p1', '2026-01-01', '2026-01-01')")
        conn.execute("INSERT INTO batches VALUES ('b1', 'p1', 'B1', '', 'b1', '2026-01-01', '2026-01-01')")
        conn.execute(
            "INSERT INTO documents (id, project_id, batch_id, original_filename, stored_filename, file_path, file_ext, mime_type, file_size, file_hash, page_count, doc_type, imported_at, updated_at) "
            "VALUES ('d1', 'p1', 'b1', 'compiled.pdf', 'compiled.pdf', 'compiled.pdf', '.pdf', 'application/pdf', 100, 'h1', 3, 'transfer_certificate', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO pages (id, document_id, project_id, batch_id, page_number, image_path, thumbnail_path, doc_type, created_at, updated_at) "
            "VALUES ('pg1', 'd1', 'p1', 'b1', 1, 'i1.png', 't1.webp', 'transfer_certificate', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO pages (id, document_id, project_id, batch_id, page_number, image_path, thumbnail_path, doc_type, created_at, updated_at) "
            "VALUES ('pg2', 'd1', 'p1', 'b1', 2, 'i2.png', 't2.webp', 'marksheet', '2026-01-01', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO pages (id, document_id, project_id, batch_id, page_number, image_path, thumbnail_path, doc_type, created_at, updated_at) "
            "VALUES ('pg3', 'd1', 'p1', 'b1', 3, 'i3.png', 't3.webp', 'marksheet', '2026-01-01', '2026-01-01')"
        )
        ent_rows = [
            ("e1", "pg1", "student_name", "Gourangi Ashapure", "gourangi ashapure"),
            ("e2", "pg1", "mother_name", "Sunita Ashapure", "sunita ashapure"),
            ("e3", "pg1", "father_name", "Rupesh Ashapure", "rupesh ashapure"),
            ("e4", "pg2", "student_name", "Gourangi Ashapure", "gourangi ashapure"),
            ("e5", "pg2", "mother_name", "Sunita Ashapure", "sunita ashapure"),
            ("e6", "pg3", "student_name", "Divyansh Soni", "divyansh soni"),
            ("e7", "pg3", "father_name", "Dinesh Soni", "dinesh soni"),
        ]
        for eid, pid, fn, ov, nv in ent_rows:
            conn.execute(
                "INSERT INTO entities VALUES (?, 'd1', ?, 'p1', 'b1', ?, ?, ?, '', 0.9, 0, '2026-01-01')",
                (eid, pid, fn, ov, nv),
            )
        summary = rebuild_project_clusters(conn, "p1")
        assert summary["student_clusters"] == 2
        view = get_project_clusters_data(conn, "p1")
        gourangi = next(c for c in view["student_clusters"] if "gourangi" in c["cluster_name"].lower())
        assert gourangi["page_count"] == 2
        assert len(view["doc_type_groups"]) == 2

