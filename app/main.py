"""FastAPI application entrypoint."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app import __version__
from app.api.routes import protected, router
from app.config import get_settings
from app.database.db import get_db
from app.workers.processor import get_processor

STATIC_DIR = Path(__file__).resolve().parent / "static"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    settings.ensure_directories()
    get_db(settings)
    processor = get_processor(settings)
    processor.start()
    logger.info(
        "Metadata API v%s started (ocr=%s, ollama=%s)",
        __version__,
        processor.ocr_service.engine,
        settings.ollama_base_url,
    )
    try:
        yield
    finally:
        processor.stop()
        logger.info("Metadata API stopped")


def create_app() -> FastAPI:
    app = FastAPI(
        title="PDF Metadata Extraction API",
        description=(
            "Upload one PDF and receive one consolidated metadata record "
            "via OCR, embeddings, semantic retrieval and LLM analysis."
        ),
        version=__version__,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["*"],
    )
    app.include_router(router)
    app.include_router(protected)

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def ui_home():
            return FileResponse(
                STATIC_DIR / "index.html",
                headers={
                    "Cache-Control": "no-store, no-cache, must-revalidate",
                    "Pragma": "no-cache",
                },
            )

    @app.middleware("http")
    async def no_cache_static_js_css(request, call_next):
        response = await call_next(request)
        path = request.url.path
        if path.startswith("/static/") and (
            path.endswith(".js") or path.endswith(".css") or path.endswith(".html")
        ):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    return app


app = create_app()
