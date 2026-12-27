from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from sample_data.generate_samples import (
    _create_page_image,
    _save_scanned_pdf,
    generate_sample_collection,
)


@pytest.fixture()
def paperseek_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "paperseek_data"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    from backend.core.config import settings

    settings.data_dir = data_dir.resolve()
    settings.ocr_engine = "auto"
    settings.ocr_lang = "hi+en"
    settings.use_gpu = False
    settings.ensure_dirs()

    from backend.main import create_app

    app = create_app()
    with TestClient(app) as client:
        yield client, app, settings


def _wait_for_queue_idle(client: TestClient, timeout: float = 90.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = client.get("/api/processing/status").json()
        if st["queued_count"] == 0 and st["processing_count"] == 0:
            return st
        time.sleep(0.35)
    raise TimeoutError("Processing queue did not finish within timeout")


def test_01_project_and_batch_isolation(paperseek_app, tmp_path: Path):
    client, _, _ = paperseek_app

    p1 = client.post("/api/projects", json={"name": "Student Records 2026"}).json()
    p2 = client.post("/api/projects", json={"name": "Employee Records"}).json()
    assert p1["id"] != p2["id"]

    b1 = client.post(f"/api/projects/{p1['id']}/batches", json={"name": "Batch Alpha"}).json()
    b2 = client.post(f"/api/projects/{p1['id']}/batches", json={"name": "Batch Beta"}).json()
    b3 = client.post(f"/api/projects/{p2['id']}/batches", json={"name": "Staff Batch"}).json()

    # Rename project and batch
    p1_upd = client.patch(f"/api/projects/{p1['id']}", json={"name": "Students 2026"}).json()
    assert p1_upd["name"] == "Students 2026"
    b1_upd = client.patch(f"/api/batches/{b1['id']}", json={"name": "Batch Alpha Updated"}).json()
    assert b1_upd["name"] == "Batch Alpha Updated"

    # Import distinct documents into each batch
    doc_a = tmp_path / "alpha_doc.png"
    _create_page_image([("ZebraAlphaMarker Rohan Verma", "en", 32)]).save(doc_a)
    doc_b = tmp_path / "beta_doc.png"
    _create_page_image([("MangoBetaMarker Deepak Joshi", "en", 32)]).save(doc_b)
    doc_c = tmp_path / "staff_doc.png"
    _create_page_image([("PayrollStaffMarker Kavita Rao", "en", 32)]).save(doc_c)

    client.post(f"/api/batches/{b1['id']}/import-paths", json={"paths": [str(doc_a)]})
    client.post(f"/api/batches/{b2['id']}/import-paths", json={"paths": [str(doc_b)]})
    client.post(f"/api/batches/{b3['id']}/import-paths", json={"paths": [str(doc_c)]})
    _wait_for_queue_idle(client)

    # Strict project boundary check
    res_p1 = client.get("/api/search", params={"q": "PayrollStaffMarker", "project_id": p1["id"]}).json()
    assert res_p1["total"] == 0

    res_p2 = client.get("/api/search", params={"q": "PayrollStaffMarker", "project_id": p2["id"]}).json()
    assert res_p2["total"] == 1

    # Strict batch boundary check within same project
    res_b1 = client.get(
        "/api/search",
        params={"q": "MangoBetaMarker", "project_id": p1["id"], "batch_id": b1["id"]},
    ).json()
    assert res_b1["total"] == 0

    res_b2 = client.get(
        "/api/search",
        params={"q": "MangoBetaMarker", "project_id": p1["id"], "batch_id": b2["id"]},
    ).json()
    assert res_b2["total"] == 1


def test_02_to_06_import_incremental_search_visual_and_deletion(paperseek_app, tmp_path: Path):
    client, _, cfg = paperseek_app

    proj = client.post("/api/projects", json={"name": "School Demo 2026"}).json()
    batch = client.post(f"/api/projects/{proj['id']}/batches", json={"name": "Admission Batch 01"}).json()

    # Generate 5 core samples + 5 additional docs = 10 initial documents
    samples_dir = tmp_path / "samples"
    sample_files = generate_sample_collection(samples_dir)
    for idx in range(5):
        extra = samples_dir / f"extra_record_{idx}.png"
        _create_page_image(
            [
                (f"ADMISSION RECORD #{idx + 10}", "bold", 30),
                (f"Student Name: StudentNumber{idx} Kumar", "en", 28),
                ("Address: Indore, MP", "en", 28),
            ]
        ).save(extra)
        sample_files.append(extra)

    assert len(sample_files) == 10
    imp1 = client.post(
        f"/api/batches/{batch['id']}/import-paths",
        json={"paths": [str(p) for p in sample_files]},
    ).json()
    assert imp1["imported_count"] == 10
    assert imp1["error_count"] == 0

    st = _wait_for_queue_idle(client, timeout=180.0)
    assert st["failed_count"] == 0

    docs_before = client.get(f"/api/batches/{batch['id']}/documents").json()
    assert len(docs_before) == 10
    # Verify multi-page PDF page count (rahul_admission_form_multipage.pdf has 2 pages)
    multipage = next(d for d in docs_before if "multipage" in d["original_filename"])
    assert multipage["page_count"] == 2

    processed_map_before = {d["id"]: d["processed_at"] for d in docs_before}

    # Test 3: Incremental import of 2 NEW docs + 1 DUPLICATE
    new_dir = tmp_path / "new_docs"
    new_dir.mkdir()
    new1 = new_dir / "incremental_doc_1.png"
    new2 = new_dir / "incremental_doc_2.png"
    _create_page_image([("VikramDeletionTarget Singh", "en", 32)]).save(new1)
    _create_page_image([("NehaRemainingTarget Gupta", "en", 32)]).save(new2)

    imp2 = client.post(
        f"/api/batches/{batch['id']}/import-paths",
        json={"paths": [str(new1), str(new2), str(sample_files[0])]},
    ).json()
    assert imp2["imported_count"] == 2
    assert imp2["duplicate_count"] == 1
    _wait_for_queue_idle(client, timeout=90.0)

    docs_after = client.get(f"/api/batches/{batch['id']}/documents").json()
    assert len(docs_after) == 12
    # Existing 10 documents must remain untouched (identical processed_at)
    for d in docs_after:
        if d["id"] in processed_map_before:
            assert d["processed_at"] == processed_map_before[d["id"]]

    # Test 4: Search (exact, partial, number, Hindi, English, OCR fuzzy error)
    for q, min_hits in [
        ("Rahul Sharma", 1),
        ("Mahesh Sharma", 1),
        ("2012", 1),
        ("Kannod", 1),
        ("जन्म प्रमाण पत्र", 1),
        ("transfer certificate", 1),
        ("Rahu1 Shrma", 1),  # Fuzzy OCR-typo tolerance
        ("VikramDeletionTarget", 1),
    ]:
        sr = client.get("/api/search", params={"q": q, "project_id": proj["id"]}).json()
        assert sr["total"] >= min_hits, f"Expected search hits for {q!r}, got {sr}"

    # Test 5: Visual results, thumbnails, full images, snippet highlight, OCR correction
    sr_rahul = client.get("/api/search", params={"q": "Rahul Sharma", "project_id": proj["id"]}).json()
    top = sr_rahul["results"][0]
    assert "<mark class=\"ps-highlight\">" in top["snippet"]
    thumb_resp = client.get(top["thumbnail_url"])
    assert thumb_resp.status_code == 200
    assert len(thumb_resp.content) > 500
    img_resp = client.get(top["image_url"])
    assert img_resp.status_code == 200

    # Handwriting sample check (verify independent processing of cursive-style sample)
    hw_doc = next(d for d in docs_after if "handwritten" in d["original_filename"])
    hw_detail = client.get(f"/api/documents/{hw_doc['id']}").json()
    assert hw_detail["document"]["status"] == "COMPLETED"
    assert len(hw_detail["pages"]) == 1

    # OCR correction preserves original_text & updates search index immediately
    target_page = hw_detail["pages"][0]
    corr = client.patch(
        f"/api/pages/{target_page['id']}/ocr",
        json={"corrected_text": target_page["original_text"] + "\nManualCorrectionMarker9988"},
    )
    assert corr.status_code == 200
    sr_corr = client.get("/api/search", params={"q": "ManualCorrectionMarker9988", "project_id": proj["id"]}).json()
    assert sr_corr["total"] == 1

    # Test 6: Deletion removes from search, moves source file to trash, leaves others intact
    del_id = next(d["id"] for d in docs_after if "incremental_doc_1" in d["original_filename"])
    del_resp = client.delete(f"/api/documents/{del_id}")
    assert del_resp.status_code == 200

    sr_deleted = client.get("/api/search", params={"q": "VikramDeletionTarget", "project_id": proj["id"]}).json()
    assert sr_deleted["total"] == 0
    assert (cfg.trash_dir / del_id).exists()

    sr_remaining = client.get("/api/search", params={"q": "NehaRemainingTarget", "project_id": proj["id"]}).json()
    assert sr_remaining["total"] == 1


def test_07_crash_recovery(paperseek_app, tmp_path: Path):
    client, app, cfg = paperseek_app
    from backend.core.database import db_session

    proj = client.post("/api/projects", json={"name": "Recovery Project"}).json()
    batch = client.post(f"/api/projects/{proj['id']}/batches", json={"name": "Recovery Batch"}).json()

    img_p = tmp_path / "recover_me.png"
    _create_page_image([("RecoverySuccessMarker7711", "en", 32)]).save(img_p)

    # Pause worker so we can simulate interrupted PROCESSING state cleanly
    client.post("/api/processing/pause")
    imp = client.post(f"/api/batches/{batch['id']}/import-paths", json={"paths": [str(img_p)]}).json()
    doc_id = imp["results"][0]["document_id"]

    with db_session(cfg=cfg) as conn:
        conn.execute("UPDATE processing_jobs SET status = 'PROCESSING' WHERE document_id = ?", (doc_id,))
        conn.execute("UPDATE documents SET status = 'PROCESSING' WHERE id = ?", (doc_id,))

    # Simulate application restart recovery
    worker = app.state.worker
    recovered = worker.recover_incomplete_jobs()
    assert recovered >= 1

    client.post("/api/processing/resume")
    _wait_for_queue_idle(client, timeout=60.0)

    sr = client.get("/api/search", params={"q": "RecoverySuccessMarker7711", "project_id": proj["id"]}).json()
    assert sr["total"] == 1
