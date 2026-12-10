"""The backend application. In the core it listens only on localhost."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from importlib.resources import files
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session, sessionmaker
from starlette.exceptions import HTTPException as StarletteHTTPException

from ariadne_doc_assistant.api import auth
from ariadne_doc_assistant.api.access import router as access_router
from ariadne_doc_assistant.api.changes import router as changes_router
from ariadne_doc_assistant.api.errors import ApiError
from ariadne_doc_assistant.api.jobs import router as jobs_router
from ariadne_doc_assistant.api.models import router as models_router
from ariadne_doc_assistant.api.overview import router as overview_router
from ariadne_doc_assistant.api.proposals import router as proposals_router
from ariadne_doc_assistant.api.tokens import router as tokens_router
from ariadne_doc_assistant.api.triggers import router as triggers_router
from ariadne_doc_assistant.configuration import AriadneConfig
from ariadne_doc_assistant.sign_in import Clock, Provider
from ariadne_doc_assistant.storage.sync import sync_configuration


FRONTEND_DIR = Path(str(files("ariadne_doc_assistant") / "frontend"))
"""Where the Docker image puts the built frontend."""


def _api() -> FastAPI:
    app = FastAPI(title="Ariadne", docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None)
    app.include_router(triggers_router)
    app.include_router(changes_router)
    app.include_router(proposals_router)
    app.include_router(models_router)
    app.include_router(jobs_router)
    app.include_router(overview_router)
    app.include_router(tokens_router)
    app.include_router(access_router)
    app.include_router(auth.router)
    return app


def openapi_schema() -> dict:
    """The API description, without a database; the types of the frontend are generated from it."""
    return _api().openapi()


def create_app(
    config: AriadneConfig,
    session_factory: sessionmaker[Session],
    frontend_dir: Path = FRONTEND_DIR,
    clock: Clock | None = None,
) -> FastAPI:
    provider = Provider(config.sign_in, os.environ) if config.sign_in else None
    with session_factory.begin() as session:
        sync_configuration(session, config)

    app = _api()
    app.state.config = config
    app.state.session_factory = session_factory
    app.state.clock = clock or (lambda: datetime.now(UTC))
    app.state.provider = provider
    if provider is not None:
        auth.install(app)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, error: ApiError) -> JSONResponse:
        return JSONResponse(status_code=error.status, content=error.body())

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, error: RequestValidationError) -> JSONResponse:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc'] if p != 'body') or 'body'}: "
            f"{'unknown field' if e['type'] == 'extra_forbidden' else e['msg']}"
            for e in error.errors()
        )
        return JSONResponse(status_code=400, content={"error": "invalid_request", "message": problems})

    @app.exception_handler(StarletteHTTPException)
    async def _http(_: Request, error: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(status_code=error.status_code, content={"error": "http_error", "message": str(error.detail)})

    _serve_frontend(app, frontend_dir)
    return app


def _serve_frontend(app: FastAPI, root: Path) -> None:
    """Files of the build as they are; any other path outside /api and /auth gets index.html for the frontend
    routes."""
    root = root.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def _frontend(path: str) -> FileResponse:
        if path.split("/", 1)[0] in ("api", "auth"):
            raise StarletteHTTPException(404, "Not Found")
        file = (root / path).resolve()
        if path and file.is_relative_to(root) and file.is_file():
            return FileResponse(file)
        index = root / "index.html"
        if not index.is_file():
            raise StarletteHTTPException(404, "Not Found")
        return FileResponse(index)
