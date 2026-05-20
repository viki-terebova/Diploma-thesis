from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from ariadne_doc_assistant.api.routes import router as api_router
from ariadne_doc_assistant.config import settings
from ariadne_doc_assistant.logging_conf import configure_logging


configure_logging(settings.log_level)

LANDING_PAGE_PATH = Path(__file__).resolve().parent / "templates" / "landing.html"

app = FastAPI(
    title=settings.app_name,
    summary="Connector-oriented documentation maintenance service",
    description="Ariadne receives source events, prepares documentation update proposals, and applies accepted changes through documentation connectors.",
    version="0.1.0",
    docs_url="/openapi",
    redoc_url=None,
    openapi_url="/openapi.json",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(api_router)


@app.get("/", include_in_schema=False, response_class=HTMLResponse)
def landing_page() -> HTMLResponse:
    return HTMLResponse(content=LANDING_PAGE_PATH.read_text(encoding="utf-8"))

assets_dir = settings.project_root / "assets"
if assets_dir.exists():
    app.mount("/assets", StaticFiles(directory=Path(assets_dir)), name="assets")

static_dir = Path(__file__).resolve().parent / "static"
if static_dir.exists():
    app.mount("/static", StaticFiles(directory=static_dir), name="static")


def main() -> None:
    import uvicorn

    uvicorn.run("ariadne_doc_assistant.main:app", host=settings.host, port=settings.port, reload=False)
