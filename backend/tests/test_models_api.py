"""`GET /api/models`: the allowed models for the screens.

Requirements checked here:
- every allowed model is listed in the order of the configuration with its name, location, steps, prices,
  and the steps it is the default of;
- addresses, keys, and the names of their variables are never listed.
"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from ariadne_doc_assistant.api.app import create_app
from ariadne_doc_assistant.configuration import AriadneConfig, ModelConfig, SourceConfig


def test_the_allowed_models_are_listed_without_addresses(tmp_path: Path, db) -> None:
    config = AriadneConfig(
        clones_dir=tmp_path,
        sources=[SourceConfig(name="s", url="u", branch="main", watched_files=["a.yaml"])],
        default_team="team-docs",
        models=[
            ModelConfig(name="small", location="local", steps=["select_sections"], base_url_env="SMALL_URL",
                        default_for=["select_sections"]),
            ModelConfig(name="large", api_key_env="LARGE_KEY", price_input_per_million_tokens=2.5,
                        price_output_per_million_tokens=10, default_for=["generate"]),
        ],
    )
    answer = TestClient(create_app(config, db)).get("/api/models")
    assert answer.status_code == 200
    assert answer.json() == [
        {"name": "small", "location": "local", "steps": ["select_sections"], "price_input_per_million_tokens": None,
         "price_output_per_million_tokens": None, "default_for": ["select_sections"]},
        {"name": "large", "location": "external", "steps": ["select_sections", "generate"],
         "price_input_per_million_tokens": 2.5, "price_output_per_million_tokens": 10.0, "default_for": ["generate"]},
    ]
    assert "SMALL_URL" not in answer.text and "LARGE_KEY" not in answer.text and "ARIADNE_MODEL" not in answer.text
