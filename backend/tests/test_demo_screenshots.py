"""The screenshots and videos of the demo, `demo/screenshots.py`.

The script drives a real browser against a real Ariadne and deletes all data of the demo, so these tests run only
when ARIADNE_DEMO_E2E=1 and Ariadne runs (`docker compose up -d`).

Requirements checked here:
- without --yes, the script asks before it deletes anything, and stops without deleting on any answer but yes;
- the script starts the demo again and runs the nine representative scenarios;
- change, refunds, cash, apple-pay, retry-delay: a proposal is accepted, and no proposal is left for review;
- declined-cards: a proposal is accepted in a second version, and no proposal is left for review;
- refactor: its change has no proposal, or every proposal is rejected as not needing documentation;
- leaked-secret: the script decides nothing about its proposals;
- broken: its trigger fails and no change is stored;
- every question of the model has an answer;
- every scenario has screenshots and exactly one video, which plays, in one new folder of demo/screenshots;
- no file is empty;
- the trigger token is never printed.
When sign-in is on, the API reads sign in as the demo person, as the script does.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "demo" / "screenshots.py"
OUTPUT = ROOT / "demo" / "screenshots"
SITE = os.environ.get("ARIADNE_URL", "http://localhost:8000")
USER = "eva"
PASSWORD = os.environ.get("ARIADNE_DEMO_USER_PASSWORD", "")
SCENARIOS = ["change", "refunds", "cash", "apple-pay", "leaked-secret", "retry-delay", "declined-cards", "refactor",
             "broken"]
ACCEPTED = ["change", "refunds", "cash", "apple-pay", "retry-delay"]
OPEN = {"ready_for_review", "needs_context"}
VIDEO = {".mp4", ".webm"}
TOKEN = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{43}(?![A-Za-z0-9_-])")

pytestmark = pytest.mark.skipif(os.environ.get("ARIADNE_DEMO_E2E") != "1",
                                reason="deletes the data of the demo; set ARIADNE_DEMO_E2E=1 to run it")


class Api:
    """GET requests to Ariadne, signed in as the demo person when sign-in is on."""

    def __init__(self) -> None:
        from playwright.sync_api import sync_playwright

        self.playwright = sync_playwright().start()
        self.context = self.playwright.request.new_context(storage_state=self.signed_in())

    def signed_in(self) -> dict | None:
        probe = self.playwright.request.new_context()
        status = probe.get(SITE + "/api/session").status
        probe.dispose()
        if status != 401:
            return None
        if not PASSWORD:
            pytest.fail("Sign-in is on: set ARIADNE_DEMO_USER_PASSWORD, with the value from `.env`.", pytrace=False)
        browser = self.playwright.chromium.launch()
        context = browser.new_context()
        page = context.new_page()
        page.goto(SITE + "/auth/login")
        page.fill("#username", USER)
        page.fill("#password", PASSWORD)
        page.click("#kc-login")
        page.wait_for_url(SITE + "/**")
        state = context.storage_state()
        browser.close()
        return state

    def get(self, path: str):
        response = self.context.get(SITE + path)
        assert response.status == 200, f"GET {path} -> {response.status}"
        return response.json()

    def close(self) -> None:
        self.context.dispose()
        self.playwright.stop()


def run(*args: str, answer: str = "") -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=ROOT, input=answer, capture_output=True,
                          text=True, timeout=6 * 3600)


def demo_module():
    spec = importlib.util.spec_from_file_location("ariadne_demo_script", ROOT / "demo" / "demo.py")
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    return demo


def commit_of(subject: str) -> str:
    return subprocess.run(["git", "log", "--format=%H", "--grep", f"^{re.escape(subject)}$", "-n", "1"],
                          cwd=ROOT / "demo" / "repos" / "payment-config", capture_output=True, text=True,
                          check=True).stdout.strip()


def change_of(api: Api, subject: str) -> dict:
    version = commit_of(subject)
    trigger = next(t for t in api.get("/api/triggers?repository=payment-config") if t["version"] == version)
    assert trigger["change_code"], f"no change for {subject!r}"
    detail = api.get(f"/api/changes/{trigger['change_code']}")
    assert not detail["process"]["active"]
    return detail


def proposals_of(api: Api, subject: str) -> list[dict]:
    return [api.get(f"/api/proposals/{p['code']}") for p in change_of(api, subject)["proposals"]]


def answered(api: Api, proposal: dict) -> bool:
    versions = [api.get(f"/api/proposals/{proposal['code']}/versions/{v['number']}") for v in proposal["versions"]]
    return all(q["answer"] for v in versions for q in v["questions"])


def plays(video: Path) -> bool:
    import imageio_ffmpeg

    frames, _seconds = imageio_ffmpeg.count_frames_and_secs(str(video))
    return frames > 0


def folders() -> set[Path]:
    return {p for p in OUTPUT.iterdir() if p.is_dir()} if OUTPUT.exists() else set()


def test_without_yes_nothing_is_deleted() -> None:
    assert SCRIPT.exists()
    api = Api()
    try:
        changes = api.get("/api/changes")
        repos = (ROOT / "demo" / "repos").exists()
        result = run(answer="n\n")
        assert result.returncode != 0
        assert api.get("/api/changes") == changes
        assert (ROOT / "demo" / "repos").exists() == repos
    finally:
        api.close()


def test_the_scenarios_are_reviewed_in_the_browser() -> None:
    before = folders()
    result = run("--yes")
    assert result.returncode == 0, result.stdout + result.stderr
    assert not TOKEN.search(result.stdout + result.stderr)

    demo = demo_module()
    subjects = {**{name: message.splitlines()[0] for name, (message, _) in demo.SCENARIOS.items()},
                **{name: message.splitlines()[0] for name, (message, _) in demo.CODE_SCENARIOS.items()}}
    api = Api()
    try:
        reviewed = []
        for scenario in ACCEPTED:
            proposals = proposals_of(api, subjects[scenario])
            assert any(p["state"] == "accepted" for p in proposals), scenario
            assert not any(p["state"] in OPEN for p in proposals), scenario
            reviewed += [p for p in proposals if p["state"] == "accepted"]
        renewed = proposals_of(api, subjects["declined-cards"])
        assert any(p["state"] == "accepted" and len(p["versions"]) >= 2 for p in renewed)
        assert not any(p["state"] in OPEN for p in renewed)
        reviewed += [p for p in renewed if p["state"] == "accepted"]
        for p in proposals_of(api, subjects["refactor"]):
            assert p["state"] == "rejected"
            assert (p["decisions"][-1]["action"], p["decisions"][-1]["reason"]) == ("reject", "no_documentation_needed")
        for p in proposals_of(api, "Move the database to a new host"):
            assert p["decisions"] == []
        assert all(answered(api, p) for p in reviewed)

        broken = commit_of("Break the catalog")
        trigger = next(t for t in api.get("/api/triggers?repository=payment-config") if t["version"] == broken)
        assert trigger["result"] == "failed"
        assert trigger["change_code"] is None
    finally:
        api.close()

    new = folders() - before
    assert len(new) == 1
    run_folder = new.pop()
    for scenario in SCENARIOS:
        files = list((run_folder / scenario).iterdir())
        assert any(f.suffix == ".png" for f in files), scenario
        videos = [f for f in files if f.suffix in VIDEO]
        assert len(videos) == 1, scenario
        assert plays(videos[0]), scenario
        assert all(f.stat().st_size > 0 for f in files), scenario
