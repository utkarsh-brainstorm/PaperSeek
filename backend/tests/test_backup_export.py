from __future__ import annotations

import zipfile
from pathlib import Path

from fastapi.testclient import TestClient


def test_backup_and_metadata_export_and_settings(tmp_path: Path, monkeypatch):
    data_dir = tmp_path / "data"
    monkeypatch.setenv("PAPERSEEK_DATA_DIR", str(data_dir))
    monkeypatch.setenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

    from backend.core.config import settings

    settings.data_dir = data_dir.resolve()
    settings.ensure_dirs()

    from backend.main import create_app

    app = create_app()
    with TestClient(app) as client:
        # Pause worker so test runs fast
        client.post("/api/processing/pause")

        p = client.post("/api/projects", json={"name": "Backup Proj"}).json()
        b = client.post(f"/api/projects/{p['id']}/batches", json={"name": "Batch 1"}).json()

        # Settings update persistence
        upd = client.patch("/api/settings", json={"theme": "dark", "render_dpi": 250}).json()
        assert upd["theme"] == "dark"
        assert upd["render_dpi"] == 250
        got = client.get("/api/settings").json()
        assert got["theme"] == "dark"

        # Backup ZIP creation
        bkp = client.post("/api/backup").json()
        assert bkp["created"] is True
        zip_file = Path(bkp["path"])
        assert zip_file.exists()
        with zipfile.ZipFile(zip_file, "r") as zf:
            names = zf.namelist()
            assert "database/paperseek.db" in names

        # Metadata CSV export
        exp = client.get("/api/export/metadata")
        assert exp.status_code == 200
        assert "Document ID,Project,Batch,Filename" in exp.text
