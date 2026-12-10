"""The backend serves the built frontend.

Requirements checked here:
- the built files are served from the frontend directory: `/` and every path outside `/api` that is not
  a file return `index.html`, so that the routes of the frontend work after a reload;
- files of the build (scripts, styles) are served as they are;
- `/api` stays the API: an unknown API path is a 404 in the error form of section 9.1, never the page;
- without a built frontend the API works and `/` is a 404;
- the API description used to generate the types of the frontend can be written without a
  database and is the description of the running backend.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from ariadne_doc_assistant.api.app import create_app, openapi_schema
from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig

INDEX = "<!doctype html><title>Ariadne</title><div id=root></div>"


@pytest.fixture
def config(tmp_path: Path) -> AriadneConfig:
    return AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="payment-config", url="u", branch="main", watched_files=["*.yaml"])],
        default_team="team-docs",
        models=[ModelConfig(name="m")],
    )


@pytest.fixture
def built(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(INDEX, encoding="utf-8")
    (root / "assets" / "app.js").write_text("console.log('ariadne')", encoding="utf-8")
    return root


def test_the_page_and_its_routes_return_index(config, db: sessionmaker[Session], built: Path) -> None:
    client = TestClient(create_app(config, db, frontend_dir=built))
    for path in ("/", "/changes", "/changes/12"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert response.text == INDEX
        assert response.headers["content-type"].startswith("text/html")


def test_files_of_the_build_are_served(config, db: sessionmaker[Session], built: Path) -> None:
    client = TestClient(create_app(config, db, frontend_dir=built))
    response = client.get("/assets/app.js")
    assert response.status_code == 200
    assert response.text == "console.log('ariadne')"


def test_files_outside_the_build_are_never_served(config, db: sessionmaker[Session], built: Path) -> None:
    (built.parent / "secret.txt").write_text("not for the browser", encoding="utf-8")
    client = TestClient(create_app(config, db, frontend_dir=built))
    for path in ("/%2e%2e/secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/..%5csecret.txt"):
        response = client.get(path)
        assert "not for the browser" not in response.text, path


def test_the_api_is_not_replaced_by_the_page(config, db: sessionmaker[Session], built: Path) -> None:
    client = TestClient(create_app(config, db, frontend_dir=built))
    assert client.get("/api/changes").status_code == 200
    response = client.get("/api/nothing-here")
    assert response.status_code == 404
    assert response.json()["error"] == "http_error"


def test_without_a_build_only_the_api_is_served(config, db: sessionmaker[Session], tmp_path: Path) -> None:
    client = TestClient(create_app(config, db, frontend_dir=tmp_path / "missing"))
    assert client.get("/api/changes").status_code == 200
    assert client.get("/").status_code == 404


def test_the_api_description_is_that_of_the_running_backend(config, db: sessionmaker[Session], built: Path) -> None:
    running = create_app(config, db, frontend_dir=built).openapi()
    assert openapi_schema() == running
    assert "/api/changes/{code}" in running["paths"]
    assert not any(not path.startswith("/api/") for path in running["paths"])
