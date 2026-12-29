from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api import advanced, batches, documents, processing, projects, search
from backend.api.processing import load_effective_settings
from backend.core.config import settings
from backend.core.database import db_session, init_db
from backend.workers.processing_worker import ProcessingWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("paperseek")


def _apply_saved_settings() -> None:
    try:
        with db_session() as conn:
            eff = load_effective_settings(conn)
        settings.ocr_engine = str(eff["ocr_engine"])
        settings.ocr_lang = str(eff["ocr_lang"])
        settings.hardware_mode = str(eff.get("hardware_mode", "auto"))
        settings.use_gpu = bool(eff["use_gpu"])
        settings.enable_preprocessing = bool(eff["enable_preprocessing"])
        settings.enable_clustering = bool(eff.get("enable_clustering", False))
        settings.enable_experimental_classifier = bool(eff.get("enable_experimental_classifier", False))
        settings.enable_experimental_extractor = bool(eff.get("enable_experimental_extractor", False))
        settings.render_dpi = int(eff["render_dpi"])
        settings.vlm_enabled = bool(eff["vlm_enabled"])
        settings.vlm_endpoint = str(eff["vlm_endpoint"])
        settings.vlm_model = str(eff["vlm_model"])
    except Exception as exc:
        logger.warning("Could not load saved settings: %s", exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.ensure_dirs()
    from backend.services.model_manager import resolve_paddlex_home

    paddlex_home = resolve_paddlex_home(settings)
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(paddlex_home))
    init_db()
    _apply_saved_settings()

    worker = ProcessingWorker(settings)
    app.state.worker = worker
    worker.start()
    logger.info("PaperSeek backend initialized at %s", settings.data_dir)
    try:
        yield
    finally:
        worker.stop()
        logger.info("PaperSeek backend shut down cleanly")


def create_app() -> FastAPI:
    app = FastAPI(
        title="PaperSeek API",
        version=settings.app_version,
        lifespan=lifespan,
    )

    app.include_router(projects.router)
    app.include_router(batches.router)
    app.include_router(documents.router)
    app.include_router(search.router)
    app.include_router(processing.router)
    app.include_router(advanced.router)

    dist_dir = settings.frontend_dist_dir
    if dist_dir.exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="API endpoint not found")
            candidate = (dist_dir / full_path).resolve()
            if full_path and candidate.is_file() and candidate.is_relative_to(dist_dir.resolve()):
                return FileResponse(str(candidate))
            index_file = dist_dir / "index.html"
            if index_file.exists():
                return FileResponse(str(index_file))
            raise HTTPException(status_code=404, detail="Frontend build not found")

    return app


app = create_app()


if __name__ == "__main__":
    uvicorn.run(
        "backend.main:app",
        host="127.0.0.1",
        port=settings.port,
        reload=False,
        log_level="info",
    )
