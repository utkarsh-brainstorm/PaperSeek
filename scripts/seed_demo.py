from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient

from backend.core.config import settings
from backend.main import create_app
from sample_data.generate_samples import generate_sample_collection


def seed_demo() -> None:
    sample_files = generate_sample_collection(ROOT_DIR / "sample_data" / "generated")
    app = create_app()
    with TestClient(app) as client:
        projects = client.get("/api/projects").json()
        existing = next((p for p in projects if p["name"] == "Student Records 2026"), None)
        if existing:
            proj = existing
        else:
            proj = client.post(
                "/api/projects",
                json={
                    "name": "Student Records 2026",
                    "description": "Sample school admission forms, birth certificates, TCs, and marksheets",
                },
            ).json()

        batches = client.get(f"/api/projects/{proj['id']}/batches").json()
        batch = next((b for b in batches if b["name"] == "Batch 001 (Sample)"), None)
        if not batch:
            batch = client.post(
                f"/api/projects/{proj['id']}/batches",
                json={"name": "Batch 001 (Sample)", "description": "Bilingual Hindi/English sample records"},
            ).json()

        imp = client.post(
            f"/api/batches/{batch['id']}/import-paths",
            json={"paths": [str(p) for p in sample_files]},
        ).json()
        print("Import summary:", {k: imp[k] for k in ("imported_count", "duplicate_count", "error_count")})

        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            st = client.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                print(
                    f"Indexed! Completed={st['completed_count']} Failed={st['failed_count']}"
                )
                break
            time.sleep(0.5)


if __name__ == "__main__":
    seed_demo()
