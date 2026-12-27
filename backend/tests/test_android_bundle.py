from __future__ import annotations

import json
import time
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from sample_data.generate_samples import _create_page_image


def test_android_manual_cluster_zip_import_and_ocr(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    from backend.core.config import settings

    settings.data_dir = data_dir.resolve()
    settings.ensure_dirs()

    # Build a synthetic PaperSeek Capture Android ZIP bundle (3:4 portrait JPEGs)
    stage = tmp_path / "android_stage"
    c1_dir = stage / "clusters" / "001_Gourangi_Ashapure"
    c2_dir = stage / "clusters" / "002_Divyansh_Soni"
    c1_dir.mkdir(parents=True)
    c2_dir.mkdir(parents=True)

    p1 = c1_dir / "page_001.jpg"
    p2 = c1_dir / "page_002.jpg"
    p3 = c2_dir / "page_001.jpg"
    _create_page_image([("TRANSFER CERTIFICATE", "bold", 34), ("Student Name: Gourangi Ashapure", "en", 30)], width=1200, height=1600).save(p1, quality=88)
    _create_page_image([("MARKSHEET", "bold", 34), ("Student Name: Gourangi Ashapure", "en", 30)], width=1200, height=1600).save(p2, quality=88)
    _create_page_image([("MIGRATION CERTIFICATE", "bold", 34), ("Student Name: Divyansh Soni", "en", 30)], width=1200, height=1600).save(p3, quality=88)

    manifest = {
        "schema_version": "1.0",
        "app": "paperseek-android",
        "session_name": "Mobile_Test",
        "mode": "manual_cluster",
        "total_pages": 3,
        "clusters": [
            {
                "id": "cl-1",
                "name": "Gourangi Ashapure",
                "page_count": 2,
                "pages": [
                    {"file": "clusters/001_Gourangi_Ashapure/page_001.jpg", "page_number": 1},
                    {"file": "clusters/001_Gourangi_Ashapure/page_002.jpg", "page_number": 2},
                ],
            },
            {
                "id": "cl-2",
                "name": "Divyansh Soni",
                "page_count": 1,
                "pages": [
                    {"file": "clusters/002_Divyansh_Soni/page_001.jpg", "page_number": 1},
                ],
            },
        ],
    }

    zip_path = tmp_path / "PaperSeek_Mobile_Test.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.write(p1, "clusters/001_Gourangi_Ashapure/page_001.jpg")
        zf.write(p2, "clusters/001_Gourangi_Ashapure/page_002.jpg")
        zf.write(p3, "clusters/002_Divyansh_Soni/page_001.jpg")

    from backend.main import create_app

    app = create_app()
    with TestClient(app) as client:
        proj = client.post("/api/projects", json={"name": "Mobile Sync Project"}).json()
        batch = client.post(f"/api/projects/{proj['id']}/batches", json={"name": "Phone Batch 1"}).json()

        with zip_path.open("rb") as f:
            imp = client.post(
                f"/api/batches/{batch['id']}/import",
                files={"files": ("PaperSeek_Mobile_Test.zip", f, "application/zip")},
            ).json()

        assert imp["imported_count"] == 3
        assert imp["error_count"] == 0

        deadline = time.monotonic() + 90.0
        while time.monotonic() < deadline:
            st = client.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                break
            time.sleep(0.25)

        clusters = client.get(f"/api/projects/{proj['id']}/clusters").json()
        names = {c["cluster_name"]: c for c in clusters["student_clusters"]}
        assert "Gourangi Ashapure" in names
        assert names["Gourangi Ashapure"]["page_count"] == 2
        assert names["Gourangi Ashapure"]["needs_verification"] is False
        assert "Divyansh Soni" in names
        assert names["Divyansh Soni"]["page_count"] == 1

        sr = client.get("/api/search", params={"q": "Divyansh Soni", "project_id": proj["id"]}).json()
        assert sr["total"] == 1
