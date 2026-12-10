"""Screenshots and videos of representative scenarios, reviewed in a real browser.

    python demo/screenshots.py [--yes] [scenario ...]

The script starts the demo again from nothing: it deletes all data of Ariadne and demo/repos, starts Ariadne,
creates a new trigger token, and runs `init`. Then it runs the given scenarios one after another and reviews their
proposals in a visible Chromium browser. The default scenarios, in this order:

    change          Accept of every proposal
    refunds         Accept
    cash            Accept
    apple-pay       Accept
    leaked-secret   nothing: the proposals are shown, the document with the password is left by hand
    retry-delay     Accept
    declined-cards  Wrong text, then Accept of the new version
    refactor        nothing; a proposal, if there is one, is rejected as not needing documentation
    broken          nothing: the failed trigger is shown on the overview; it must be the last scenario

The questions of the model are answered with a fixed text per scenario. The browser moves only by clicks, with a
visible cursor. Each scenario has its own video, demo/screenshots/<date-time>/<scenario>/demo.mp4, next to its
screenshots (full page; a second page without video takes them). While Ariadne works, a label at the bottom says
what is waited for; the wait itself is cut out of the video, and a second label then says how long it took and how
long each step took. When sign-in is on, the script first signs in as the demo person eva (password from
ARIADNE_DEMO_USER_PASSWORD, required), and the pages and the API reads use this sign-in. The browser
opens Ariadne at http://localhost:8000, the address of the redirect_uri in demo/ariadne.yaml. Install:
`pip install -r demo/requirements.txt`, then `python -m playwright install chromium`.
"""

from __future__ import annotations

import argparse
import math
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable

from playwright.sync_api import APIRequestContext, Browser, Locator, Page, sync_playwright
from playwright.sync_api import Error as PlaywrightError

import demo

COMPOSE_DIR = demo.ROOT.parent
OUTPUT = demo.ROOT / "screenshots"
SITE = "http://localhost:8000"
USER = "eva"
PASSWORD = os.environ.get("ARIADNE_DEMO_USER_PASSWORD", "")
DEFAULT = ["change", "refunds", "cash", "apple-pay", "leaked-secret", "retry-delay", "declined-cards", "refactor",
           "broken"]
SHOWN_ONLY = {"leaked-secret"}
LAST = "broken"
LIMIT = 1800
SIGN_IN_LIMIT = 120
POLL = 2
VIEWPORT = {"width": 1440, "height": 900}

ANSWERS = {
    "change": "Unpaid orders are now cancelled after 60 seconds instead of 30 seconds. max_retries is the number of "
              "payment attempts before the order is cancelled. The database moved to a new host; the host name is "
              "internal. Nothing else changed.",
    "refunds": "A customer can now ask for a refund within 14 days after the delivery instead of 48 hours. The "
               "window is set by payment.refund_window_days. Nothing else changed.",
    "cash": "Cash on delivery is no longer available, because the couriers no longer collect cash. Customers can "
            "still pay by card or by bank transfer. Nothing else changed.",
    "apple-pay": "Customers can now pay with Apple Pay at the checkout, for orders up to max_amount_eur. "
                 "Nothing else changed.",
    "retry-delay": "Before retry number n, the shop now waits 5 × n seconds instead of 2 × n seconds. "
                   "The payment provider asked for longer pauses. Nothing else changed.",
    "declined-cards": "A declined card is now retried like any other failed payment. Some banks decline a card "
                      "for a moment and accept it later. The limit MAX_ATTEMPTS = 3 still applies. "
                      "Nothing else changed.",
    "refactor": "The change only renames a parameter of should_retry. The behaviour of the shop is the same.",
}
WRONG_TEXT = ("The new rule is at the end and is easy to miss. Start with it: declined cards are now retried too. "
              "Then give the retry times.")
WORKING = {"draft", "applying"}
DECIDED = {"accepted", "rejected", "outdated", "apply_failed", "superseded"}
OPEN = {"ready_for_review", "needs_context"}
ENDED = {"done", "failed", "cancelled"}
UPDATING = "Updating"

WAITING_FOR = {
    "process_trigger": "Waiting for Ariadne: reading the commit…",
    "resolve_change": "Waiting for the model: finding the affected documentation sections…",
    "prepare_proposal": "Waiting for the model: writing the proposal for {document}…",
    "process_again": "Waiting for the model: writing the proposal for {document}…",
    "regenerate": "Waiting for the model: rewriting the proposal for {document} after your {feedback}…",
    "write_proposal": "Waiting for Ariadne: writing the accepted text to the docs repository…",
}
STEP_NAMES = {
    "process_trigger": ("reading the commit", False),
    "resolve_change": ("affected sections", False),
    "prepare_proposal": ("proposal", True),
    "process_again": ("proposal", True),
    "regenerate": ("new version", True),
    "write_proposal": ("writing to the docs", False),
}

TYPING = 45
LONG_WAIT = 3
LABEL_MS = 3000
SUMMARY_MS = 3500
READ_SPEED = 450
MOVE_SPEED = 1400
FPS = 25

CURSOR = """
(() => {
  const KEY = "demo-cursor";
  let at = { x: 720, y: 450 };
  try { at = JSON.parse(sessionStorage.getItem(KEY)) || at; } catch (e) {}
  const cursor = document.createElement("div");
  cursor.id = "demo-cursor";
  cursor.innerHTML = '<svg width="28" height="28" viewBox="0 0 28 28"><path d="M3 2 L3 22 L9 16 L13 25 L17 23 L13 15 L21 15 Z" '
    + 'fill="#111" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  cursor.style.cssText = "position:fixed;left:0;top:0;width:28px;height:28px;pointer-events:none;z-index:2147483647;"
    + "transition:transform 120ms ease;transform-origin:3px 2px;";
  const ring = document.createElement("div");
  ring.style.cssText = "position:fixed;width:36px;height:36px;margin:-18px 0 0 -18px;border-radius:50%;"
    + "border:3px solid #d97706;pointer-events:none;z-index:2147483646;opacity:0;transition:opacity 300ms, transform 300ms;";
  const label = document.createElement("div");
  label.id = "demo-label";
  label.style.cssText = "position:fixed;left:50%;bottom:28px;transform:translateX(-50%);padding:10px 18px;"
    + "border-radius:999px;background:#1f2937;color:#fff;font:600 15px system-ui,sans-serif;max-width:90vw;"
    + "box-shadow:0 6px 20px rgba(0,0,0,.25);pointer-events:none;z-index:2147483645;display:none;";
  function place(x, y) {
    at = { x, y };
    cursor.style.left = (x - 3) + "px";
    cursor.style.top = (y - 2) + "px";
    ring.style.left = x + "px";
    ring.style.top = y + "px";
    try { sessionStorage.setItem(KEY, JSON.stringify(at)); } catch (err) {}
  }
  function ease(t) { return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; }
  function animate(ms, step) {
    return new Promise((done) => {
      const start = performance.now();
      function frame(now) {
        const t = Math.min(1, (now - start) / ms);
        step(ease(t));
        if (t < 1) requestAnimationFrame(frame); else done();
      }
      requestAnimationFrame(frame);
    });
  }
  window.__demo = {
    at: () => at,
    glide(x, y, ms) {
      const from = { ...at };
      return animate(ms, (k) => place(from.x + (x - from.x) * k, from.y + (y - from.y) * k));
    },
    scroll(top, ms) {
      const page = document.scrollingElement;
      const from = page.scrollTop;
      return animate(ms, (k) => { page.scrollTop = from + (top - from) * k; });
    },
    label(text) {
      label.textContent = text || "";
      label.style.display = text ? "block" : "none";
    },
  };
  place(at.x, at.y);
  document.addEventListener("mousemove", (e) => place(e.clientX, e.clientY), true);
  document.addEventListener("mousedown", () => {
    cursor.style.transform = "scale(0.85)";
    ring.style.transition = "none";
    ring.style.opacity = "1";
    ring.style.transform = "scale(0.6)";
    requestAnimationFrame(() => {
      ring.style.transition = "opacity 400ms, transform 400ms";
      ring.style.opacity = "0";
      ring.style.transform = "scale(1.6)";
    });
  }, true);
  document.addEventListener("mouseup", () => { cursor.style.transform = "scale(1)"; }, true);
  function add() {
    document.body.appendChild(label);
    document.body.appendChild(ring);
    document.body.appendChild(cursor);
  }
  if (document.body) add(); else document.addEventListener("DOMContentLoaded", add);
})();
"""


def warn(text: str) -> None:
    print(f"WARNING: {text}", flush=True)


_api: APIRequestContext | None = None


def get(path: str):
    response = _api.get(SITE + path)
    if response.status != 200:
        raise RuntimeError(f"GET {path} -> {response.status}")
    return response.json()


def holds(check) -> bool:
    try:
        return bool(check())
    except (OSError, RuntimeError, PlaywrightError):
        return False


def wait(check, what: str, limit: int = LIMIT) -> bool:
    """Polls `check` until it is true; on timeout, warns and returns False."""
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if holds(check):
            return True
        time.sleep(POLL)
    warn(f"{what} did not finish within {limit} seconds; the screenshots show the state as it is.")
    return False


def compose(*args: str, capture: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", "compose", *args], cwd=COMPOSE_DIR, capture_output=capture, text=True)


def remove_readonly(function, path, _info) -> None:
    os.chmod(path, stat.S_IWRITE)
    function(path)


def start_again() -> None:
    if compose("down", "-v").returncode != 0:
        sys.exit("docker compose down -v failed.")
    if demo.REPOS.exists():
        shutil.rmtree(demo.REPOS, onerror=remove_readonly)
    if compose("up", "--build", "-d").returncode != 0:
        sys.exit("docker compose up --build -d failed.")
    deadline = time.monotonic() + 120
    while True:
        created = compose("exec", "-T", "backend", "ariadne", "tokens", "create", "--source", "payment-config",
                          "--name", "demo", capture=True)
        if created.returncode == 0 and created.stdout.strip():
            demo._token = created.stdout.strip()
            break
        if time.monotonic() > deadline:
            sys.exit(f"No trigger token could be created: {created.stderr.strip()}")
        time.sleep(POLL)


def login_form(page: Page) -> bool:
    page.goto(SITE + "/auth/login")
    return page.locator("#username").is_visible()


def signed_in(browser: Browser) -> dict | None:
    """The browser state of the demo person after sign-in, once the sign-in page opens; None when sign-in
    is off."""
    status, _ = demo.request("GET", "/api/session")
    if status != 401:
        return None
    if not PASSWORD:
        sys.exit("Sign-in is on: set ARIADNE_DEMO_USER_PASSWORD, with the value from `.env`.")
    context = browser.new_context(viewport=VIEWPORT)
    page = context.new_page()
    deadline = time.monotonic() + SIGN_IN_LIMIT
    while not holds(lambda: login_form(page)):
        if time.monotonic() > deadline:
            sys.exit(f"The sign-in page did not open within {SIGN_IN_LIMIT} seconds; is Keycloak running?")
        time.sleep(POLL)
    page.fill("#username", USER)
    page.fill("#password", PASSWORD)
    page.click("#kc-login")
    page.wait_for_url(SITE + "/**")
    state = context.storage_state()
    context.close()
    return state


def initialise() -> None:
    demo.main("init")
    version = demo.git("rev-parse", "HEAD")
    wait(lambda: trigger_of(version) is not None, "The first trigger")


def trigger_of(version: str) -> dict | None:
    """The trigger of the version once the worker has handled it."""
    for t in get("/api/triggers?repository=payment-config"):
        if t["version"] == version and t["result"] != "waiting":
            return t
    return None


def change_settled(code: str) -> bool:
    detail = get(f"/api/changes/{code}")
    return (detail["outcome"] is not None and not detail["process"]["active"]
            and all(p["state"] not in WORKING or p["failure_reason"] for p in detail["proposals"]))


def proposal(code: str) -> dict:
    return get(f"/api/proposals/{code}")


def proposal_settled(code: str, versions: int = 1) -> bool:
    p = proposal(code)
    return (not p["process"]["active"] and len(p["versions"]) >= versions
            and (p["state"] not in WORKING or p["failure_reason"] is not None))


def jobs() -> list[dict]:
    return get("/api/jobs")


def ended_jobs() -> set[str]:
    return {j["code"] for j in jobs() if j["state"] in ENDED}


def moment(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def duration(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min {seconds % 60} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def summary(total: float, steps: list[dict], done: bool) -> str:
    """The label after a wait: how long it took, and how long each step of Ariadne took."""
    head = f"Done in {duration(total)}" if done else f"Not finished after {duration(total)}"
    times: dict[str, list[float]] = {}
    for j in steps:
        if j["type"] in STEP_NAMES and j["started_at"] and j["finished_at"]:
            seconds = (moment(j["finished_at"]) - moment(j["started_at"])).total_seconds()
            times.setdefault(STEP_NAMES[j["type"]][0], []).append(seconds)
    parts = [head]
    for name, countable in dict.fromkeys(STEP_NAMES.values()):
        if name not in times:
            continue
        count = len(times[name])
        shown = f"{count} {name}s" if countable and count > 1 else name
        parts.append(f"{shown} {duration(sum(times[name]))}")
    return " · ".join(parts)


def cut_expression(cuts: list[tuple[float, float]]) -> str:
    """The frames to keep: every frame outside the cuts."""
    merged: list[list[float]] = []
    for start, end in sorted(cuts):
        if end - start < 0.05:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    if not merged:
        return ""
    return "not(" + "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in merged) + ")"


def make_video(raw: Path, cuts: list[tuple[float, float]], target: Path) -> Path:
    """One video from the recording; returns the raw recording itself when ffmpeg is missing or fails."""
    try:
        import imageio_ffmpeg
    except ImportError:
        warn("imageio-ffmpeg is not installed; the video is the raw recording, with the waits.")
        return raw
    keep = cut_expression(cuts)
    video_filter = f"fps={FPS},select='{keep}',setpts=N/({FPS}*TB)" if keep else f"fps={FPS}"
    command = [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(raw), "-vf", video_filter,
               "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
               "-movflags", "+faststart", str(target)]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        warn(f"ffmpeg failed: {result.stderr.strip()[-500:]}; the video is the raw recording.")
        return raw
    return target


class Run:
    """The recorded page of one scenario that a viewer sees, and a camera page without video for the screenshots."""

    def __init__(self, browser: Browser, folder: Path, state: dict | None) -> None:
        self.folder = folder
        self.folder.mkdir(parents=True)
        self.raw = self.folder / "raw"
        self.seen = ended_jobs()
        self.documents: dict[str, str] = {}
        self.feedback = "comment"
        self.camera_context = browser.new_context(viewport=VIEWPORT, storage_state=state)
        self.camera = self.camera_context.new_page()
        self.context = browser.new_context(viewport=VIEWPORT, storage_state=state, record_video_dir=str(self.raw),
                                           record_video_size=VIEWPORT)
        self.context.add_init_script(CURSOR)
        self.page = self.context.new_page()
        self.start = time.monotonic()
        self.cuts: list[tuple[float, float]] = []
        self.shots = 0

    def now(self) -> float:
        return time.monotonic() - self.start

    @contextmanager
    def quiet(self):
        """Work outside the recorded page; it is cut out of the video."""
        start = self.now()
        try:
            yield
        finally:
            self.cuts.append((start, self.now()))

    def shot(self, label: str, path: str, tab_name: str | None = None,
             prepare: Callable[[Page], None] | None = None) -> None:
        with self.quiet():
            self.camera.goto(SITE + path)
            self.camera.wait_for_load_state("networkidle")
            if tab_name:
                self.camera.get_by_role("tab", name=re.compile(f"^{tab_name}")).click()
            if prepare:
                prepare(self.camera)
            self.camera.wait_for_timeout(400)
            self.shots += 1
            self.camera.screenshot(path=str(self.folder / f"{self.shots:02d}-{label}.png"), full_page=True)

    def label(self, text: str) -> None:
        self.page.evaluate("text => window.__demo.label(text)", text)

    def document(self, code: str) -> str:
        if code not in self.documents:
            self.documents[code] = proposal(code)["document_path"]
        return self.documents[code]

    def waiting_for(self, what: str) -> str:
        """What Ariadne works on now, from the job it runs or the next one it takes."""
        listed = jobs()
        current = [j for j in listed if j["state"] == "taken"] or [j for j in listed if j["state"] == "waiting"][-1:]
        for j in current:
            if j["type"] in WAITING_FOR:
                document = self.document(j["proposal_code"]) if j["proposal_code"] else "the document"
                return WAITING_FOR[j["type"]].format(document=document, feedback=self.feedback)
        return f"Waiting for Ariadne: {what}…"

    def waiting(self, check, what: str, limit: int = LIMIT) -> bool:
        """Waits for Ariadne while the recorded page updates itself; a long wait is cut out, with labels."""
        start = time.monotonic()
        cut_from = None
        done = False
        while time.monotonic() - start < limit:
            if holds(check):
                done = True
                break
            if time.monotonic() - start >= LONG_WAIT:
                text = None
                try:
                    text = self.waiting_for(what)
                except (OSError, RuntimeError, PlaywrightError):
                    pass
                if text:
                    self.label(text)
                if cut_from is None:
                    cut_from = self.now() + LABEL_MS / 1000
            self.page.wait_for_timeout(1000)
        if not done:
            warn(f"{what[0].upper()}{what[1:]} did not finish within {limit} seconds; "
                 "the screenshots show the state as it is.")
        updating = self.page.get_by_role("status").filter(has_text=UPDATING)
        settle = time.monotonic()
        while updating.count() > 0 and time.monotonic() - settle < 15:
            self.page.wait_for_timeout(300)
        total = time.monotonic() - start
        finished = [j for j in jobs() if j["state"] in ENDED and j["code"] not in self.seen]
        self.seen |= {j["code"] for j in finished}
        if cut_from is not None:
            if self.now() > cut_from:
                self.cuts.append((cut_from, self.now()))
            self.label(summary(total, finished, done))
            self.page.wait_for_timeout(SUMMARY_MS)
            self.label("")
        pause(self.page, 900)
        return done

    def finish(self) -> Path | None:
        pause(self.page, 1500)
        video = self.page.video
        self.context.close()
        self.camera_context.close()
        if video is None:
            return None
        raw = Path(video.path())
        made = make_video(raw, self.cuts, self.folder / "demo.mp4")
        if made == raw:
            made = raw.rename(self.folder / "demo.webm")
        shutil.rmtree(self.raw, ignore_errors=True)
        return made


def pause(page: Page, ms: int = 1200) -> None:
    page.wait_for_timeout(ms)


def scroll_to(page: Page, top: float, speed: float) -> None:
    """Scrolls smoothly; `speed` is in pixels per second."""
    now = page.evaluate("document.scrollingElement.scrollTop")
    bottom = page.evaluate("document.scrollingElement.scrollHeight - innerHeight")
    top = max(0, min(top, bottom))
    distance = abs(top - now)
    if distance < 2:
        return
    ms = max(350, distance / speed * 1000)
    page.evaluate("([top, ms]) => window.__demo.scroll(top, ms)", [top, ms])


def bring_into_view(page: Page, target: Locator) -> None:
    box = target.bounding_box()
    if box is None:
        return
    height = VIEWPORT["height"]
    if box["y"] < 60 or box["y"] + box["height"] > height - 60:
        now = page.evaluate("document.scrollingElement.scrollTop")
        scroll_to(page, now + box["y"] + box["height"] / 2 - height / 2, MOVE_SPEED)
        pause(page, 200)


def glide(page: Page, x: float, y: float) -> None:
    """Moves the visible cursor smoothly to (x, y), then the real mouse to the same point."""
    at = page.evaluate("window.__demo.at()")
    distance = math.hypot(x - at["x"], y - at["y"])
    ms = min(1100, max(450, 350 + distance * 0.7))
    page.evaluate("([x, y, ms]) => window.__demo.glide(x, y, ms)", [x, y, ms])
    page.mouse.move(x, y)


def point(page: Page, target: Locator) -> None:
    target.wait_for(state="visible")
    bring_into_view(page, target)
    box = target.bounding_box()
    if box is not None:
        glide(page, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    pause(page, 250)


def click(page: Page, target: Locator) -> None:
    point(page, target)
    target.click()
    pause(page, 700)


def type_into(page: Page, target: Locator, text: str) -> None:
    click(page, target)
    target.press_sequentially(text, delay=TYPING)
    pause(page, 800)


def look(page: Page) -> None:
    """Scrolls slowly to the end of the page and back, for the video."""
    bottom = page.evaluate("document.scrollingElement.scrollHeight - innerHeight")
    if bottom < 40:
        pause(page, 1500)
        return
    scroll_to(page, bottom, READ_SPEED)
    pause(page, 900)
    scroll_to(page, 0, MOVE_SPEED)
    pause(page, 600)


def tab(page: Page, name: str) -> None:
    click(page, page.get_by_role("tab", name=re.compile(f"^{name}")))


def show_proposal(run: Run, code: str, label: str) -> None:
    tab(run.page, "Sections")
    look(run.page)
    run.shot(label, f"/proposals/{code}", "Sections")


def answer_questions(run: Run, code: str, text: str | None) -> None:
    page = run.page
    for _ in range(3):
        p = proposal(code)
        if p["state"] != "needs_context":
            return
        if text is None:
            warn(f"{code} asks questions, and the script has no answer for them.")
            return
        form = page.get_by_role("form", name="Answer the questions of the model")
        form.wait_for()
        boxes = form.locator("textarea")
        for i in range(boxes.count()):
            type_into(page, boxes.nth(i), text)

        def fill(camera: Page) -> None:
            fields = camera.get_by_role("form", name="Answer the questions of the model").locator("textarea")
            for i in range(fields.count()):
                fields.nth(i).fill(text)

        run.shot(f"{code}-answers", f"/proposals/{code}", prepare=fill)
        click(page, form.get_by_role("button", name="Send the answers"))
        run.feedback = "answers"
        run.waiting(lambda: proposal_settled(code, len(p["versions"]) + 1), f"the new version of {code}")
    if proposal(code)["state"] == "needs_context":
        warn(f"{code} still asks questions.")


def wrong_text(run: Run, code: str) -> None:
    page = run.page
    before = len(proposal(code)["versions"])
    click(page, page.get_by_role("button", name="Wrong text"))
    form = page.get_by_role("form", name="Request a new version")
    type_into(page, form.get_by_label("What is wrong with the text"), WRONG_TEXT)

    def fill(camera: Page) -> None:
        camera.get_by_role("button", name="Wrong text").click()
        camera.get_by_role("form", name="Request a new version").get_by_label("What is wrong with the text").fill(
            WRONG_TEXT)

    run.shot(f"{code}-wrong-text", f"/proposals/{code}", prepare=fill)
    click(page, form.get_by_role("button", name="Request a new version"))
    run.feedback = "comment"
    run.waiting(lambda: proposal_settled(code, before + 1), f"the new version of {code}")


def decide(run: Run, code: str, action: str) -> None:
    page = run.page
    if action == "accept":
        click(page, page.get_by_role("button", name="Accept", exact=True))
        group = page.get_by_role("group", name="Confirm acceptance")
        click(page, group.get_by_role("button", name="Accept and write"))
    else:
        click(page, page.get_by_role("button", name="Reject", exact=True))
        form = page.get_by_role("form", name="Reject the proposal")
        click(page, form.locator('input[value="no_documentation_needed"]'))
        click(page, form.get_by_role("button", name="Reject", exact=True))
    run.waiting(lambda: proposal(code)["state"] in DECIDED, f"the decision of {code}", limit=300)
    tab(page, "Sections")
    look(page)
    run.shot(f"{code}-{proposal(code)['state']}", f"/proposals/{code}", "Sections")


def review(run: Run, scenario: str, code: str) -> None:
    state = proposal(code)["state"]
    if state not in OPEN:
        warn(f"{code} is {state}; it is not reviewed.")
        return
    if scenario == "refactor":
        decide(run, code, "reject")
        return
    answer_questions(run, code, ANSWERS.get(scenario))
    if scenario == "declined-cards" and proposal(code)["state"] == "ready_for_review":
        wrong_text(run, code)
        show_proposal(run, code, f"{code}-version-{len(proposal(code)['versions'])}")
        answer_questions(run, code, ANSWERS[scenario])
    if proposal(code)["state"] == "ready_for_review":
        decide(run, code, "accept")
    else:
        warn(f"{code} is {proposal(code)['state']}; it is not accepted.")


def commit(scenario: str) -> str:
    if scenario in demo.SCENARIOS:
        message, replacements = demo.SCENARIOS[scenario]
        return demo.commit(message, {demo.CONFIG: demo.changed(demo.CONFIG, replacements)})
    if scenario in demo.CODE_SCENARIOS:
        message, replacements = demo.CODE_SCENARIOS[scenario]
        return demo.commit(message, {demo.CODE: demo.changed(demo.CODE, replacements)})
    if scenario == "leaked-secret":
        return demo.leaked_secret()
    return demo.broken()


def known() -> list[str]:
    return [*demo.SCENARIOS, *demo.CODE_SCENARIOS, "leaked-secret", LAST]


def play(run: Run, scenario: str) -> None:
    page = run.page
    page.goto(SITE + "/")
    page.wait_for_load_state("networkidle")
    pause(page, 1500)
    with run.quiet():
        try:
            version = commit(scenario)
        except SystemExit as error:
            warn(f"{scenario} could not be committed: {error}")
            return
        demo.trigger(version)
    run.waiting(lambda: trigger_of(version) is not None, f"the trigger of {scenario}")
    t = trigger_of(version)
    if scenario == LAST:
        click(page, page.locator("aside").get_by_role("link", name=re.compile("^Overview")))
        page.wait_for_load_state("networkidle")
        look(page)
        run.shot("overview", "/")
        if t is None or t["result"] != "failed":
            warn(f"The trigger of {scenario} is {t['result'] if t else 'not handled'}, not failed.")
        return
    code = t["change_code"] if t else None
    click(page, page.locator("aside").get_by_role("link", name="Changes", exact=True))
    if code is None:
        warn(f"No change was recorded for {scenario}.")
        run.shot("changes", "/changes")
        return
    click(page, page.get_by_role("link", name=code, exact=True))
    run.waiting(lambda: change_settled(code), f"the change {code}")
    tab(page, "Changes")
    look(page)
    run.shot("change", f"/changes/{code}", "Changes")
    tab(page, "Sections")
    look(page)
    run.shot("change-sections", f"/changes/{code}", "Sections")
    for i, p in enumerate(get(f"/api/changes/{code}")["proposals"]):
        if i > 0:
            click(page, page.get_by_role("link", name=re.compile(re.escape(code))).first)
        click(page, page.get_by_role("link", name=p["code"], exact=True).first)
        show_proposal(run, p["code"], p["code"])
        if scenario not in SHOWN_ONLY:
            review(run, scenario, p["code"])


def scenario_run(browser: Browser, folder: Path, state: dict | None, scenario: str) -> Path | None:
    print(f"\n=== {scenario} ===", flush=True)
    run = Run(browser, folder / scenario, state)
    try:
        play(run, scenario)
    finally:
        video = run.finish()
    return video


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", help=f"scenarios, default: {' '.join(DEFAULT)}")
    parser.add_argument("--yes", action="store_true", help="do not ask before deleting the data")
    args = parser.parse_args()
    scenarios = args.scenarios or DEFAULT
    unknown = [s for s in scenarios if s not in known()]
    if unknown:
        parser.error(f"unknown scenario {', '.join(unknown)}; known: {', '.join(known())}")
    if LAST in scenarios[:-1]:
        parser.error(f"{LAST} must be the last scenario: no change is stored after it")
    if not args.yes:
        try:
            answer = input("This deletes all data of Ariadne and demo/repos. Continue? [y/N] ")
        except EOFError:
            answer = ""
        if answer.strip().lower() not in {"y", "yes"}:
            sys.exit("Nothing was deleted.")
    global _api
    start_again()
    folder = OUTPUT / datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    folder.mkdir(parents=True)
    videos = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=False)
        try:
            state = signed_in(browser)
            _api = playwright.request.new_context(storage_state=state)
            initialise()
            for scenario in scenarios:
                videos.append(scenario_run(browser, folder, state, scenario))
        finally:
            browser.close()
    print(f"\nScreenshots: {folder}")
    for video in videos:
        print(f"Video: {video}")


if __name__ == "__main__":
    main()
