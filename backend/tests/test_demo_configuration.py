"""The configuration of the demo, `demo/ariadne.yaml`.

Requirements checked here:
- it is valid;
- it lists the allowed models of the demo, each with its own variables for the address and the key: a model
  server in the local network, OpenRouter, and the fake model;
- every step has its default model, and the identifier of each model is written once, so the model of the demo
  is changed in one place.
"""

from __future__ import annotations

from pathlib import Path

from ariadne_doc_assistant.configuration import load_config

DEMO = Path(__file__).resolve().parents[2] / "demo" / "ariadne.yaml"


def test_the_demo_configuration_lists_its_models() -> None:
    config = load_config(DEMO)
    by_name = {m.name: m for m in config.models}
    fake = by_name["demo-fake"]
    assert (fake.base_url_env, fake.api_key_env, fake.location) == ("ARIADNE_FAKE_MODEL_BASE_URL", None, "local")
    local = next(m for m in config.models if m.base_url_env == "ARIADNE_MODEL_BASE_URL")
    assert (local.api_key_env, local.location) == ("ARIADNE_MODEL_API_KEY", "local")
    openrouter = next(m for m in config.models if m.base_url_env == "ARIADNE_OPENROUTER_BASE_URL")
    assert (openrouter.api_key_env, openrouter.location) == ("ARIADNE_OPENROUTER_API_KEY", "external")
    assert openrouter.name.endswith(":free")
    assert config.model_for("select_sections").name in by_name
    assert config.model_for("generate").name in by_name
    text = DEMO.read_text(encoding="utf-8")
    assert all(text.count(name) == 1 for name in by_name)


def test_there_is_one_demo_configuration() -> None:
    assert sorted(p.name for p in DEMO.parent.glob("ariadne*.yaml")) == ["ariadne.yaml"]
