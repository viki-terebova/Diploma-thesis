"""The token of the demo script, `demo/demo.py`.

Requirements checked here:
- the token comes from the variable ARIADNE_DEMO_TOKEN in the environment;
- without the variable, the script asks for it once per run;
- without an answer, the script stops with an error that names the variable;
- the token is never printed.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

DEMO_SCRIPT = Path(__file__).resolve().parents[2] / "demo" / "demo.py"
VARIABLE = "ARIADNE_DEMO_TOKEN"


def load_demo():
    spec = importlib.util.spec_from_file_location("ariadne_demo_script", DEMO_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def demo():
    return load_demo()


@pytest.fixture
def prompts(monkeypatch) -> list[str]:
    asked: list[str] = []
    monkeypatch.setattr("getpass.getpass", lambda prompt="": asked.append(prompt) or "invented-typed-token")
    return asked


def test_the_variable_in_the_environment_is_used(demo, monkeypatch, prompts) -> None:
    monkeypatch.setenv(VARIABLE, "invented-from-environment")
    assert demo.trigger_token() == "invented-from-environment"
    assert prompts == []


def test_without_the_variable_the_token_is_asked_for_once(demo, monkeypatch, prompts) -> None:
    monkeypatch.delenv(VARIABLE, raising=False)
    assert demo.trigger_token() == "invented-typed-token"
    assert demo.trigger_token() == "invented-typed-token"
    assert len(prompts) == 1


def test_without_an_answer_the_error_names_the_variable(demo, monkeypatch) -> None:
    monkeypatch.delenv(VARIABLE, raising=False)
    monkeypatch.setattr("getpass.getpass", lambda prompt="": "")
    with pytest.raises(SystemExit) as stopped:
        demo.trigger_token()
    assert VARIABLE in str(stopped.value.code)


def test_the_token_is_not_printed(demo, monkeypatch, prompts, capsys) -> None:
    monkeypatch.delenv(VARIABLE, raising=False)
    demo.trigger_token()
    monkeypatch.setenv(VARIABLE, "invented-from-environment")
    load_demo().trigger_token()
    output = capsys.readouterr()
    assert "invented-typed-token" not in output.out + output.err
    assert "invented-from-environment" not in output.out + output.err
