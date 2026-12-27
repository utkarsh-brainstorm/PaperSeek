from __future__ import annotations

import json
import sqlite3
import sys
import time
from collections import Counter
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi.testclient import TestClient
from rapidfuzz import fuzz

from backend.core.config import settings
from backend.core.database import db_session, init_db
from backend.main import create_app
from backend.services.clustering import get_project_clusters_data, rebuild_project_clusters
from backend.services.hardware import detect_hardware


def main() -> None:
    hw = detect_hardware("auto")
    print("=== Hardware Detection ===")
    print(json.dumps(hw.to_dict(), indent=2))

    if hw.resolved_tier != "dedicated":
        print("WARNING: Dedicated GPU not active; check CUDA installation.")

    # Ensure DB migrated to v2
    init_db()

    doc_id = "3fb40823-a514-47b4-9ba5-38d89dfc9098"
    project_id = "a2664193-4aee-42a4-b911-a459c095a6a1"

    cpu_dir = ROOT_DIR / "data" / "comparison_baseline" / "saint_jeromes_cpu"
    gpu_dir = ROOT_DIR / "data" / "comparison_baseline" / "saint_jeromes_gpu"
    gpu_dir.mkdir(parents=True, exist_ok=True)

    cpu_job = json.loads((cpu_dir / "document_and_job.json").read_text())["job"]
    cpu_pages = json.loads((cpu_dir / "ocr_pages.json").read_text())
    cpu_ents = json.loads((cpu_dir / "entities.json").read_text())

    # Calculate CPU duration from saved job timestamps
    from datetime import datetime

    cpu_secs = (
        datetime.fromisoformat(cpu_job["finished_at"])
        - datetime.fromisoformat(cpu_job["started_at"])
    ).total_seconds()

    # Reprocess the exact same 21-page PDF on GTX 1650 GPU
    app = create_app()
    with TestClient(app) as client:
        client.patch("/api/settings", json={"hardware_mode": "dedicated", "use_gpu": True, "enable_clustering": True})
        t0 = time.perf_counter()
        resp = client.post(f"/api/documents/{doc_id}/reprocess")
        assert resp.status_code == 200, resp.text

        deadline = time.monotonic() + 300.0
        while time.monotonic() < deadline:
            st = client.get("/api/processing/status").json()
            if st["queued_count"] == 0 and st["processing_count"] == 0:
                break
            time.sleep(0.35)
        gpu_wall_secs = time.perf_counter() - t0

        clusters = client.post(f"/api/projects/{project_id}/clusters/rebuild?reextract=false").json()

    # Export GPU snapshot
    with db_session() as conn:
        doc = dict(conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone())
        job = dict(conn.execute("SELECT * FROM processing_jobs WHERE document_id = ?", (doc_id,)).fetchone())
        gpu_pages = [
            dict(r)
            for r in conn.execute(
                """
                SELECT p.page_number, p.doc_type, p.width, p.height, p.blur_score, p.brightness_score, p.quality_flags,
                       o.original_text, o.normalized_text, o.engine_name, o.engine_version, o.language_detected, o.avg_confidence, o.processed_at
                FROM pages p
                LEFT JOIN ocr_results o ON o.page_id = p.id
                WHERE p.document_id = ?
                ORDER BY p.page_number
                """,
                (doc_id,),
            ).fetchall()
        ]
        gpu_ents = [
            dict(r)
            for r in conn.execute(
                """
                SELECT e.field_name, e.original_value, e.normalized_value, e.source_text, e.confidence, p.page_number
                FROM entities e JOIN pages p ON p.id = e.page_id
                WHERE e.document_id = ?
                ORDER BY p.page_number, e.field_name
                """,
                (doc_id,),
            ).fetchall()
        ]

    (gpu_dir / "document_and_job.json").write_text(
        json.dumps({"document": doc, "job": job}, indent=2, ensure_ascii=False)
    )
    (gpu_dir / "ocr_pages.json").write_text(json.dumps(gpu_pages, indent=2, ensure_ascii=False))
    (gpu_dir / "entities.json").write_text(json.dumps(gpu_ents, indent=2, ensure_ascii=False))
    (gpu_dir / "clusters.json").write_text(json.dumps(clusters, indent=2, ensure_ascii=False))

    gpu_job_secs = (
        datetime.fromisoformat(job["finished_at"]) - datetime.fromisoformat(job["started_at"])
    ).total_seconds()

    # Side-by-side comparison
    cpu_confs = [p["avg_confidence"] for p in cpu_pages]
    gpu_confs = [p["avg_confidence"] for p in gpu_pages]
    text_sims = [
        fuzz.ratio(cp["original_text"], gp["original_text"])
        for cp, gp in zip(cpu_pages, gpu_pages)
    ]

    report = {
        "cpu_duration_sec": round(cpu_secs, 2),
        "gpu_job_duration_sec": round(gpu_job_secs, 2),
        "gpu_wall_duration_sec": round(gpu_wall_secs, 2),
        "speedup_x": round(cpu_secs / max(gpu_job_secs, 0.01), 2),
        "cpu_avg_confidence": round(sum(cpu_confs) / len(cpu_confs), 4),
        "gpu_avg_confidence": round(sum(gpu_confs) / len(gpu_confs), 4),
        "avg_ocr_text_similarity_pct": round(sum(text_sims) / len(text_sims), 2),
        "cpu_entity_count": len(cpu_ents),
        "gpu_clean_entity_count": len(gpu_ents),
        "cpu_entity_breakdown": dict(Counter(e["field_name"] for e in cpu_ents)),
        "gpu_entity_breakdown": dict(Counter(e["field_name"] for e in gpu_ents)),
        "student_clusters_found": len(clusters["student_clusters"]),
        "doc_type_groups": {g["doc_type"]: g["count"] for g in clusters["doc_type_groups"]},
    }
    (gpu_dir / "comparison_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    print("\n=== CPU vs GTX 1650 GPU Comparison Report ===")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    print("\n=== Top Student Clusters Found ===")
    for sc in clusters["student_clusters"][:10]:
        print(
            f" - {sc['cluster_name']} ({sc['page_count']} pages, conf={sc['confidence']}): "
            + ", ".join(f"p{m['page_number']}[{m['doc_type']}]" for m in sc["members"])
        )


if __name__ == "__main__":
    main()
