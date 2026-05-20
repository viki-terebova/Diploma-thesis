from __future__ import annotations

from fastapi.testclient import TestClient

from ariadne_doc_assistant.main import app


def test_landing_page_is_served() -> None:
    with TestClient(app) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "Ariadne" in response.text


def test_domain_api_routes_are_not_registered() -> None:
    with TestClient(app) as client:
        response = client.post("/trigger", json={})

    assert response.status_code == 404
