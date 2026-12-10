"""The sign-in of the demo person in `demo/screenshots.py`.

Requirements checked here:
- after a fresh start, the script fills the sign-in form only after the sign-in page opens;
- the sign-in page counts as not open while it cannot be loaded or shows no form;
- when the sign-in page never opens, the script stops with an error after a bounded time;
- when sign-in is off, the script opens no browser page.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

DEMO = Path(__file__).resolve().parents[2] / "demo"


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += max(seconds, 0.1)


class Form:
    def __init__(self, page: "Page", selector: str) -> None:
        self.page = page
        self.selector = selector

    def is_visible(self) -> bool:
        return self.page.loaded and self.page.attempts > self.page.not_ready


class Page:
    def __init__(self, error, kind: str, not_ready: float) -> None:
        self.error = error
        self.kind = kind
        self.not_ready = not_ready
        self.attempts = 0
        self.loaded = False
        self.filled: list[str] = []

    def goto(self, url: str) -> None:
        self.attempts += 1
        self.loaded = False
        if self.kind == "unreachable" and self.attempts <= self.not_ready:
            raise self.error("net::ERR_CONNECTION_REFUSED")
        self.loaded = True

    def locator(self, selector: str) -> Form:
        return Form(self, selector)

    def fill(self, selector: str, value: str) -> None:
        if not Form(self, selector).is_visible():
            raise self.error(f"Timeout waiting for {selector}")
        self.filled.append(selector)

    def click(self, selector: str) -> None:
        pass

    def wait_for_url(self, url: str) -> None:
        pass


class Context:
    def __init__(self, page: Page) -> None:
        self.page = page

    def new_page(self) -> Page:
        return self.page

    def storage_state(self) -> dict:
        return {"cookies": ["signed-in"]}

    def close(self) -> None:
        pass


class Browser:
    def __init__(self, page: Page) -> None:
        self.page = page
        self.contexts = 0

    def new_context(self, **options) -> Context:
        self.contexts += 1
        return Context(self.page)


@pytest.fixture
def screenshots(monkeypatch):
    monkeypatch.syspath_prepend(str(DEMO))
    spec = importlib.util.spec_from_file_location("ariadne_demo_screenshots", DEMO / "screenshots.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    clock = Clock()
    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep))
    monkeypatch.setattr(module, "PASSWORD", "test-password")
    module.clock = clock
    return module


def page_of(screenshots, kind: str, not_ready: float) -> Page:
    return Page(screenshots.PlaywrightError, kind, not_ready)


@pytest.mark.parametrize("kind", ["unreachable", "no form"])
def test_the_form_is_filled_only_after_the_sign_in_page_opens(screenshots, monkeypatch, kind) -> None:
    monkeypatch.setattr(screenshots.demo, "request", lambda method, path, body=None: (401, None))
    page = page_of(screenshots, kind, not_ready=5)

    state = screenshots.signed_in(Browser(page))

    assert state == {"cookies": ["signed-in"]}
    assert page.attempts > 5
    assert "#username" in page.filled


@pytest.mark.parametrize("kind", ["unreachable", "no form"])
def test_a_sign_in_page_that_never_opens_stops_the_script(screenshots, monkeypatch, kind) -> None:
    monkeypatch.setattr(screenshots.demo, "request", lambda method, path, body=None: (401, None))
    page = page_of(screenshots, kind, not_ready=float("inf"))

    with pytest.raises(SystemExit) as stopped:
        screenshots.signed_in(Browser(page))

    assert stopped.value.code
    assert page.filled == []
    assert screenshots.clock.now < 3600


def test_sign_in_without_a_password_stops_the_script_before_a_page_opens(screenshots, monkeypatch) -> None:
    monkeypatch.setattr(screenshots.demo, "request", lambda method, path, body=None: (401, None))
    monkeypatch.setattr(screenshots, "PASSWORD", "")
    browser = Browser(page_of(screenshots, "unreachable", not_ready=0))

    with pytest.raises(SystemExit) as stopped:
        screenshots.signed_in(browser)

    assert stopped.value.code
    assert browser.contexts == 0


def test_without_sign_in_no_page_is_opened(screenshots, monkeypatch) -> None:
    monkeypatch.setattr(screenshots.demo, "request", lambda method, path, body=None: (200, {}))
    browser = Browser(page_of(screenshots, "unreachable", not_ready=0))

    assert screenshots.signed_in(browser) is None
    assert browser.contexts == 0
