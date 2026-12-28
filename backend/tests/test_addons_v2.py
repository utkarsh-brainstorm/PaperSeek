from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from sample_data.generate_samples import _create_page_image


def _make_exif_jpg_lines(path: Path, lines: list[tuple[str, str, int]], dt_str: str) -> None:
    """Create a synthetic document JPEG with multiple clean lines and explicit EXIF DateTimeOriginal."""
    img = _create_page_image(lines, width=900, height=1200)
    exif = Image.Exif()
    exif[36867] = dt_str
    exif[306] = dt_str
    img.save(path, format="JPEG", quality=88, exif=exif.tobytes())


def _make_exif_jpg(path: Path, text: str, dt_str: str) -> None:
    _make_exif_jpg_lines(path, [(text, "en", 30)], dt_str)


def _make_dated_pdf(path: Path, pages_text: list[str], pdf_mod_date: str) -> None:
    """Create a multi-page PDF with explicit ModDate metadata ('D:YYYYMMDDHHmmSSZ')."""
    doc = fitz.open()
    for txt in pages_text:
        page = doc.new_page(width=595, height=842)
        page.insert_text((72, 100), txt, fontsize=18)
    doc.set_metadata({"modDate": pdf_mod_date, "creationDate": pdf_mod_date})
    doc.save(str(path))
    doc.close()


def test_sequence_retention_and_uncompressed_downloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    from backend.core.config import settings

    settings.data_dir = data_dir.resolve()
    settings.ocr_engine = "auto"
    settings.ocr_lang = "hi+en"
    settings.use_gpu = False
    settings.hardware_mode = "cpu"
    settings.ensure_dirs()

    from backend.main import create_app

    app = create_app()
    with TestClient(app) as client:
        p1 = client.post("/api/projects", json={"name": "Saint Jeromes"}).json()
        p2 = client.post("/api/projects", json={"name": "Admissions 2027"}).json()
        b1 = client.post(f"/api/projects/{p1['id']}/batches", json={"name": "Batch 1"}).json()
        b2 = client.post(f"/api/projects/{p1['id']}/batches", json={"name": "Batch 2"}).json()
        b_p2 = client.post(f"/api/projects/{p2['id']}/batches", json={"name": "Intake"}).json()

        # Deliberately pass newer file BEFORE older EXIF / PDF timestamps
        src_dir = tmp_path / "src"
        src_dir.mkdir()
        img_late = src_dir / "z_late_scan.jpg"
        pdf_mid = src_dir / "a_mid_form.pdf"
        img_early = src_dir / "b_early_scan.jpg"

        _make_exif_jpg(img_early, "Student Name: Aarav Mehta EarlyDoc", "2026:12:20 09:00:00")
        _make_dated_pdf(
            pdf_mid,
            ["ADMISSION FORM Student Name: Aarav Mehta PageOne", "TRANSFER CERTIFICATE Aarav PageTwo"],
            "D:20261221120000Z",
        )
        _make_exif_jpg(img_late, "MARKSHEET Student Name: Kunal Rao LateDoc", "2026:12:22 16:30:00")

        imp = client.post(
            f"/api/batches/{b1['id']}/import-paths",
            json={"paths": [str(img_late), str(pdf_mid), str(img_early)]},
        ).json()
        assert imp["imported_count"] == 3

        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            st = client.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                break
            time.sleep(0.25)
        assert st["failed_count"] == 0

        docs_b1 = client.get(f"/api/batches/{b1['id']}/documents").json()
        assert [d["original_filename"] for d in docs_b1] == [
            "b_early_scan.jpg",
            "a_mid_form.pdf",
            "z_late_scan.jpg",
        ]
        # Page sequences: early=1, pdf p1=2, pdf p2=3, late=4
        assert docs_b1[0]["sequence_code"] == "Saint_Jeromes_Batch_1_00001"
        assert docs_b1[1]["sequence_code"] == "Saint_Jeromes_Batch_1_00002"
        assert docs_b1[2]["sequence_code"] == "Saint_Jeromes_Batch_1_00004"

        pdf_detail = client.get(f"/api/documents/{docs_b1[1]['id']}").json()
        assert [pg["sequence_code"] for pg in pdf_detail["pages"]] == [
            "Saint_Jeromes_Batch_1_00002",
            "Saint_Jeromes_Batch_1_00003",
        ]

        # Import into second batch of SAME project -> continues at 00005
        img_b2 = src_dir / "next_batch.jpg"
        _make_exif_jpg(img_b2, "Student Name: Priya Verma Batch2", "2026:12:23 10:00:00")
        client.post(f"/api/batches/{b2['id']}/import-paths", json={"paths": [str(img_b2)]})

        # Import into NEW project -> restarts from 00001
        img_p2 = src_dir / "new_proj.jpg"
        _make_exif_jpg(img_p2, "Student Name: Kabir Nair NewProj", "2026:12:24 10:00:00")
        client.post(f"/api/batches/{b_p2['id']}/import-paths", json={"paths": [str(img_p2)]})

        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            st = client.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                break
            time.sleep(0.25)

        docs_b2 = client.get(f"/api/batches/{b2['id']}/documents").json()
        docs_p2 = client.get(f"/api/batches/{b_p2['id']}/documents").json()
        assert docs_b2[0]["sequence_code"] == "Saint_Jeromes_Batch_2_00005"
        assert docs_p2[0]["sequence_code"] == "Admissions_2027_Intake_00001"

        # Sequence code is searchable in FTS5
        sr_seq = client.get("/api/search", params={"q": "Saint_Jeromes_Batch_1_00003", "project_id": p1["id"]}).json()
        assert sr_seq["total"] >= 1
        assert sr_seq["results"][0]["sequence_code"] == "Saint_Jeromes_Batch_1_00003"

        # Build clusters & verify uncompressed ZIP downloads
        client.post(f"/api/projects/{p1['id']}/clusters/rebuild")

        page_id = pdf_detail["pages"][0]["id"]
        dl_pg = client.get(f"/api/pages/{page_id}/download")
        assert dl_pg.status_code == 200
        assert "Saint_Jeromes_Batch_1_00002" in dl_pg.headers.get("content-disposition", "")

        dl_doc = client.get(f"/api/documents/{docs_b1[1]['id']}/download-images")
        assert dl_doc.status_code == 200
        doc_zip = tmp_path / "doc_imgs.zip"
        doc_zip.write_bytes(dl_doc.content)
        with zipfile.ZipFile(doc_zip, "r") as zf:
            infos = zf.infolist()
            assert len(infos) == 2
            assert all(inf.compress_type == zipfile.ZIP_STORED for inf in infos)

        dl_batch = client.get(f"/api/batches/{b1['id']}/download-images")
        assert dl_batch.status_code == 200
        batch_zip = tmp_path / "batch_imgs.zip"
        batch_zip.write_bytes(dl_batch.content)
        with zipfile.ZipFile(batch_zip, "r") as zf:
            infos = zf.infolist()
            assert len(infos) == 4
            assert all(inf.compress_type == zipfile.ZIP_STORED for inf in infos)

        dl_cl_students = client.get(f"/api/projects/{p1['id']}/clusters/download", params={"mode": "students"})
        assert dl_cl_students.status_code == 200
        cl_zip = tmp_path / "clusters_students.zip"
        cl_zip.write_bytes(dl_cl_students.content)
        with zipfile.ZipFile(cl_zip, "r") as zf:
            infos = zf.infolist()
            assert len(infos) >= 1
            assert all(inf.compress_type == zipfile.ZIP_STORED for inf in infos)
            assert any(inf.filename.startswith("Students/") for inf in infos)

        dl_cl_types = client.get(f"/api/projects/{p1['id']}/clusters/download", params={"mode": "types"})
        assert dl_cl_types.status_code == 200
        ct_zip = tmp_path / "clusters_types.zip"
        ct_zip.write_bytes(dl_cl_types.content)
        with zipfile.ZipFile(ct_zip, "r") as zf:
            infos = zf.infolist()
            assert len(infos) == 5
            assert all(inf.compress_type == zipfile.ZIP_STORED for inf in infos)
            assert any(inf.filename.startswith("Document_Types/") for inf in infos)


def test_snapshot_export_smart_merge_and_mirror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_a = tmp_path / "machine_a"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_a))
    monkeypatch.setenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    from backend.core.config import Settings, settings
    from backend.services.snapshot_service import (
        create_app_snapshot,
        import_app_snapshot,
        inspect_snapshot_archive,
    )

    settings.data_dir = data_a.resolve()
    settings.use_gpu = False
    settings.hardware_mode = "cpu"
    settings.ensure_dirs()

    shared_img = tmp_path / "shared_rahul.jpg"
    unique_a_img = tmp_path / "unique_a.jpg"
    unique_b_img = tmp_path / "unique_b.jpg"
    _make_exif_jpg(shared_img, "Student Name: Rahul Shared Record 9981", "2026:12:20 08:00:00")
    _make_exif_jpg(unique_a_img, "Student Name: MachineAlpha Only TokenAlpha", "2026:12:21 09:00:00")
    _make_exif_jpg(unique_b_img, "Student Name: MachineBeta Only TokenBeta", "2026:12:22 10:00:00")

    from backend.main import create_app

    # 1) Populate Machine A & export portable snapshot
    app_a = create_app()
    with TestClient(app_a) as client_a:
        proj_a = client_a.post("/api/projects", json={"name": "Shared School"}).json()
        batch_a = client_a.post(f"/api/projects/{proj_a['id']}/batches", json={"name": "Batch One"}).json()
        client_a.post(
            f"/api/batches/{batch_a['id']}/import-paths",
            json={"paths": [str(shared_img), str(unique_a_img)]},
        )
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            st = client_a.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                break
            time.sleep(0.25)

        snap_res = client_a.post("/api/snapshot/export").json()
        assert snap_res["created"] is True
        snap_zip = Path(snap_res["path"])
        assert snap_zip.exists()

    # Simulate Windows backslash relative path inside snapshot DB to test cross-OS portability
    win_snap_zip = tmp_path / "win_snapshot.zip"
    stage_win = tmp_path / "win_stage"
    with zipfile.ZipFile(snap_zip, "r") as zf:
        zf.extractall(stage_win)
    c_win = sqlite3.connect(str(stage_win / "database" / "paperseek.db"))
    c_win.execute("UPDATE documents SET file_path = REPLACE(file_path, '/', '\\')")
    c_win.execute("UPDATE pages SET image_path = REPLACE(image_path, '/', '\\')")
    c_win.commit()
    c_win.close()
    with zipfile.ZipFile(win_snap_zip, "w") as zout:
        for fp in stage_win.rglob("*"):
            if fp.is_file():
                zout.write(fp, arcname=fp.relative_to(stage_win).as_posix())

    # 2) Populate Machine B with 1 duplicate + 1 distinct document, then inspect & Smart Merge
    data_b = tmp_path / "machine_b"
    settings.data_dir = data_b.resolve()
    settings.ensure_dirs()
    app_b = create_app()
    with TestClient(app_b) as client_b:
        proj_b = client_b.post("/api/projects", json={"name": "Shared School"}).json()
        batch_b = client_b.post(f"/api/projects/{proj_b['id']}/batches", json={"name": "Batch One"}).json()
        client_b.post(
            f"/api/batches/{batch_b['id']}/import-paths",
            json={"paths": [str(shared_img), str(unique_b_img)]},
        )
        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            st = client_b.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                break
            time.sleep(0.25)

        insp = inspect_snapshot_archive(win_snap_zip, settings)
        assert insp["merge_preview"]["duplicate_documents"] == 1
        assert insp["merge_preview"]["new_documents"] == 1

        merged = import_app_snapshot(win_snap_zip, mode="merge", cfg=settings, worker=app_b.state.worker)
        assert merged["mode"] == "merge"
        assert merged["documents_skipped_duplicate"] == 1
        assert merged["documents_imported"] == 1

        # Both Machine A's and Machine B's unique records are searchable on Machine B
        assert client_b.get("/api/search", params={"q": "TokenAlpha"}).json()["total"] >= 1
        assert client_b.get("/api/search", params={"q": "TokenBeta"}).json()["total"] >= 1

        # Sequence numbers within project are strictly unique
        docs_merged = client_b.get(f"/api/batches/{batch_b['id']}/documents").json()
        assert len(docs_merged) == 3
        seq_nums = [d["sequence_number"] for d in docs_merged]
        assert len(set(seq_nums)) == 3 and all(s > 0 for s in seq_nums)

    # 3) Fresh Machine C: Mirror import replaces cleanly & serves images despite source OS paths
    data_c = tmp_path / "machine_c"
    settings.data_dir = data_c.resolve()
    settings.ensure_dirs()
    app_c = create_app()
    with TestClient(app_c) as client_c:
        mirrored = import_app_snapshot(win_snap_zip, mode="mirror", cfg=settings, worker=app_c.state.worker)
        assert mirrored["mode"] == "mirror"
        assert mirrored["documents"] == 2
        sr = client_c.get("/api/search", params={"q": "TokenAlpha"}).json()
        assert sr["total"] >= 1
        img_resp = client_c.get(sr["results"][0]["image_url"])
        assert img_resp.status_code == 200


def test_cluster_content_search_and_search_result_cluster_links(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data_cluster_search"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    from backend.core.config import settings

    settings.data_dir = data_dir.resolve()
    settings.use_gpu = False
    settings.hardware_mode = "cpu"
    settings.ensure_dirs()

    img1 = tmp_path / "rahul_tc.jpg"
    img2 = tmp_path / "anita_mark.jpg"
    _make_exif_jpg_lines(
        img1,
        [
            ("TRANSFER CERTIFICATE", "bold", 34),
            ("Student Name: Rahul Verma", "en", 30),
            ("Admission No: 4401", "en", 28),
            ("Remarks: UniqueContentKeyXYZ", "en", 28),
        ],
        "2026:12:20 11:00:00",
    )
    _make_exif_jpg_lines(
        img2,
        [
            ("MARKSHEET", "bold", 34),
            ("Student Name: Anita Desai", "en", 30),
            ("Admission No: 5509", "en", 28),
            ("Remarks: DifferentTokenABC", "en", 28),
        ],
        "2026:12:21 12:00:00",
    )

    from backend.main import create_app

    app = create_app()
    with TestClient(app) as client:
        p = client.post("/api/projects", json={"name": "Cluster Search Project"}).json()
        b = client.post(f"/api/projects/{p['id']}/batches", json={"name": "Batch 1"}).json()
        client.post(f"/api/batches/{b['id']}/import-paths", json={"paths": [str(img1), str(img2)]})

        deadline = time.monotonic() + 60.0
        while time.monotonic() < deadline:
            st = client.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                break
            time.sleep(0.25)

        client.post(f"/api/projects/{p['id']}/clusters/rebuild")

        # 1) Normal search includes student_cluster_id and student_cluster_name on matching result
        sr = client.get("/api/search", params={"q": "Rahul", "project_id": p["id"]}).json()
        assert sr["total"] >= 1
        top = sr["results"][0]
        assert top["student_cluster_id"]
        assert "Rahul" in (top["student_cluster_name"] or "")

        # 2) Cluster search by name
        cl_by_name = client.get(f"/api/projects/{p['id']}/clusters", params={"q": "Anita"}).json()
        assert len(cl_by_name["student_clusters"]) == 1
        assert "Anita" in cl_by_name["student_clusters"][0]["cluster_name"]

        # 3) Cluster search by OCR content token inside the document
        cl_by_content = client.get(
            f"/api/projects/{p['id']}/clusters",
            params={"q": "UniqueContentKeyXYZ"},
        ).json()
        assert len(cl_by_content["student_clusters"]) == 1
        assert "Rahul" in cl_by_content["student_clusters"][0]["cluster_name"]
        assert len(cl_by_content["student_clusters"][0]["matched_page_ids"]) == 1
        assert len(cl_by_content["doc_type_groups"]) >= 1


def test_storage_and_model_status_and_gpu_release_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    models_dir = tmp_path / "models_home"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PADDLE_PDX_CACHE_HOME", str(models_dir))

    from backend.core.config import settings

    settings.data_dir = data_dir.resolve()
    settings.use_gpu = False
    settings.hardware_mode = "cpu"
    settings.ensure_dirs()

    # Pre-populate one synthetic cached model folder so zero network downloads happen
    det_dir = models_dir / "official_models" / "PP-OCRv5_mobile_det"
    det_dir.mkdir(parents=True, exist_ok=True)
    (det_dir / "inference.pdiparams").write_bytes(b"0" * 32768)

    # Create a trash file to verify empty-trash reclaims space
    trash_f = settings.trash_dir / "old_junk.bin"
    trash_f.write_bytes(b"x" * 4096)

    from backend.main import create_app

    app = create_app()
    with TestClient(app) as client:
        st_res = client.get("/api/storage")
        assert st_res.status_code == 200
        st_data = st_res.json()
        assert st_data["data_dir"] == str(settings.data_dir)
        assert st_data["breakdown"]["trash_bytes"] >= 4096

        emp = client.post("/api/storage/empty-trash").json()
        assert emp["emptied"] is True
        assert emp["freed_bytes"] >= 4096

        mod_res = client.get("/api/models/status")
        assert mod_res.status_code == 200
        mod_data = mod_res.json()
        det_entry = next(m for m in mod_data["models"] if m["id"] == "PP-OCRv5_mobile_det")
        assert det_entry["installed"] is True
        assert det_entry["size_bytes"] >= 32768

        rel = client.post("/api/processing/release-gpu")
        assert rel.status_code == 200
        assert rel.json()["gpu_loaded"] is False
