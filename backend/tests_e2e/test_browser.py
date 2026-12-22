"""End-to-end browser tests: the real UI (production build) against a real backend, Ollama and Qdrant.

Everything runs on an isolated stack: temporary database, checkpoints and Qdrant storage, backend on
8797, Qdrant on 6373, UI preview on 5187. The app's real data and ports (5176/8788/6343) are untouched.
The browser is the locally installed Microsoft Edge (or Chrome), driven by Playwright; nothing is downloaded.

    cd backend; .\\.venv\\Scripts\\python -m pytest tests_e2e -q -s
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from playwright.sync_api import Browser, Page, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]
BACKEND, FRONTEND = ROOT / "backend", ROOT / "frontend"
API, UI, QPORT = 8797, 5187, 6373
BASE = f"http://127.0.0.1:{UI}"
ADMIN, ADMIN_PW = "admin", "e2e-setup-passphrase"
BOB, BOB_PW = "bob", "second-user-passphrase"
SHOTS = Path(os.environ.get("AGENTFLOW_E2E_SHOTS", tempfile.gettempdir())) / "agentflow_e2e_shots"
LONG = 15 * 60_000  # ms; real local models on CPU


# ------------------------------------------------------------------ isolated stack
class Stack:
    def __init__(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="agentflow_e2e_"))
        self.env = {**os.environ,
                    "AGENTFLOW_DB": str(self.tmp / "e2e.db"), "AGENTFLOW_CHECKPOINT_DB": str(self.tmp / "cp.db"),
                    "AGENTFLOW_QDRANT_URL": f"http://127.0.0.1:{QPORT}", "AGENTFLOW_QDRANT_STORAGE": str(self.tmp / "q"),
                    "AGENTFLOW_QDRANT_COLLECTION": "e2e", "AGENTFLOW_CORS": BASE,
                    "AGENTFLOW_MAX_PLAN_STEPS": "3", "AGENTFLOW_MAX_REVISIONS": "0",
                    "AGENTFLOW_MEMORY_MIN_SCORE": "0.5", "AGENTFLOW_BACKEND": f"http://127.0.0.1:{API}"}
        self.api: subprocess.Popen | None = None
        self.ui: subprocess.Popen | None = None

    def start_api(self) -> None:
        log = open(self.tmp / "api.log", "ab")
        self.api = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                     "--port", str(API)], cwd=BACKEND, env=self.env, stdout=log, stderr=subprocess.STDOUT)
        for _ in range(120):
            try:
                if httpx.get(f"http://127.0.0.1:{API}/api/auth/status", timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("backend did not start; see " + str(self.tmp / "api.log"))

    def kill_api(self) -> None:
        if self.api:
            self.api.kill()
            self.api.wait(10)

    def start_ui(self) -> None:
        npx = shutil.which("npx.cmd") or shutil.which("npx")
        self.ui = subprocess.Popen([npx, "vite", "preview", "--port", str(UI), "--strictPort", "--bypass-lock"], cwd=FRONTEND,
                                   env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                if httpx.get(BASE, timeout=2).status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("UI preview did not start")

    def stop(self) -> None:
        self.kill_api()
        if self.ui:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(self.ui.pid)], capture_output=True)
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              f"(Get-NetTCPConnection -LocalPort {QPORT} -State Listen -ErrorAction SilentlyContinue).OwningProcess"],
                             capture_output=True, text=True).stdout.split()
        for pid in out:  # the Qdrant instance our test backend started
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)


@pytest.fixture(scope="module")
def stack():
    s = Stack()
    try:
        s.start_api()
        s.start_ui()
        yield s
    finally:
        s.stop()


@pytest.fixture(scope="module")
def browser(stack):
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = None
        for channel in ("msedge", "chrome"):
            try:
                b = p.chromium.launch(channel=channel, headless=True)
                break
            except Exception:
                continue
        if b is None:
            pytest.skip("no locally installed Edge/Chrome")
        yield b
        b.close()


SKIP_INTRO = "sessionStorage.setItem('agentflow.intro', '1')"


def context(browser: Browser, intro: bool = False, **kw):
    """A fresh browser context; the once-per-session intro is pre-dismissed unless a test is about it."""
    ctx = browser.new_context(viewport=kw.pop("viewport", {"width": 1440, "height": 900}), **kw)
    if not intro:
        ctx.add_init_script(SKIP_INTRO)
    return ctx


@pytest.fixture(scope="module")
def admin(browser: Browser) -> Page:
    page = context(browser).new_page()
    page.set_default_timeout(30_000)
    return page


def login(page: Page, user: str, pw: str) -> None:
    page.goto(BASE)
    page.get_by_label("Username").fill(user)
    page.get_by_label("Password", exact=True).fill(pw)
    page.get_by_role("button", name="Sign in").click()
    expect(page.get_by_role("heading", name="Workspace", exact=True)).to_be_visible()


def nav(page: Page, name: str) -> None:
    page.locator("aside nav").get_by_role("button", name=name).click()


def inspector_tab(page: Page, name: str) -> None:
    page.get_by_role("tab", name=name).click()


def current_run_id(page: Page) -> str:
    return page.evaluate("() => Object.entries(localStorage).find(([k]) => k.startsWith('agentflow.run.'))?.[1]")


def api_run(page: Page, rid: str) -> dict:
    r = page.request.get(f"{BASE}/api/runs/{rid}")
    assert r.ok, r.status
    return r.json()


def wait_run(page: Page, rid: str, statuses=("completed", "failed", "cancelled"), approve=None, timeout=900) -> dict:
    """Wait for a terminal state, answering approval cards in the UI the way a user would."""
    end = time.time() + timeout
    while time.time() < end:
        run = api_run(page, rid)
        if run["status"] == "awaiting_approval" and approve is not None:
            card = page.locator("text=Human approval required")
            if card.count():
                tool = next((a["tool"] for a in run["approvals"] if a["status"] == "pending"), None)
                page.get_by_role("button", name="Approve & run" if approve(tool) else "Reject").click()
                expect(card).to_have_count(0, timeout=20_000)
        if run["status"] in statuses:
            return run
        time.sleep(2)
    raise AssertionError(f"run {rid} did not finish: {api_run(page, rid)['status']}")


def start_run(page: Page, task: str, *, preset: str = "fast", tools: bool = False, memory: bool = True) -> str:
    nav(page, "Workspace")
    expect(page.locator("select").first.locator("option", has_text="Quality")).to_have_count(1, timeout=30_000)
    page.locator("select").first.select_option(f"preset:{preset}")
    boxes = page.locator("label", has_text="Allow tool requests").locator("input")
    boxes.set_checked(tools)
    page.locator("label", has_text="Use long-term memory").locator("input").set_checked(memory)
    page.get_by_placeholder(re.compile("Describe a task")).fill(task)
    before = current_run_id(page)
    page.get_by_role("button", name="Run agents").click()
    page.wait_for_function("(b) => { const e = Object.entries(localStorage).find(([k]) => k.startsWith('agentflow.run.')); return e && e[1] !== b }", arg=before)
    return current_run_id(page)


# ------------------------------------------------------------------ tests (ordered: they share one stack)
def test_01_first_run_setup_logout_and_bad_password(admin: Page):
    admin.goto(BASE)
    expect(admin.get_by_text("First-run setup: create the administrator")).to_be_visible()
    admin.get_by_label("Username").fill(ADMIN)
    admin.get_by_label("Password", exact=True).fill(ADMIN_PW)
    admin.get_by_label("Confirm password").fill("mismatch-passphrase")
    admin.get_by_role("button", name="Create administrator").click()
    expect(admin.get_by_text("Passwords do not match")).to_be_visible()
    admin.get_by_label("Confirm password").fill(ADMIN_PW)
    admin.get_by_role("button", name="Create administrator").click()
    expect(admin.get_by_text("Welcome, admin")).to_be_visible()          # animated welcome
    expect(admin.get_by_role("heading", name="Workspace", exact=True)).to_be_visible()
    expect(admin.locator("aside")).to_contain_text("admin · admin")
    nav(admin, "Settings")
    admin.get_by_role("button", name="Sign out", exact=True).click()
    expect(admin.get_by_role("button", name="Sign in")).to_be_visible()
    assert admin.request.get(f"{BASE}/api/runs").status == 401, "session must be gone after sign-out"
    admin.get_by_label("Username").fill(ADMIN)
    admin.get_by_label("Password", exact=True).fill("wrong-passphrase")
    admin.get_by_role("button", name="Sign in").click()
    expect(admin.get_by_text("Invalid username or password")).to_be_visible()
    login(admin, ADMIN, ADMIN_PW)


def test_02_presets_listed_with_installed_models(admin: Page):
    sel = admin.locator("select").first
    expect(sel.locator("option", has_text="Quality")).to_have_count(1, timeout=30_000)  # health loads async
    opts = sel.locator("option").all_inner_texts()
    assert any("Fast · qwen2.5:1.5b" in o for o in opts) and any("Quality · qwen2.5:3b" in o for o in opts), opts


def test_03_agent_run_with_quality_preset_completes_and_stores_memory(admin: Page):
    rid = start_run(admin, "Give three short tips for writing clear commit messages.", preset="quality")
    run = wait_run(admin, rid)
    assert run["status"] == "completed", run["error"]
    assert run["model"] == "qwen2.5:3b" and run["options"]["preset"] == "quality"
    expect(admin.get_by_role("tab", name="Output")).to_have_attribute("aria-selected", "true")  # switched on completion
    expect(admin.locator("[data-testid=node-output]")).to_have_attribute("data-status", "done")
    expect(admin.locator("[data-testid=edge-reviewer-output]")).to_have_attribute("data-state", "done")
    expect(admin.locator("[data-testid=edge-particles]")).to_have_count(0)  # nothing moves once finished
    inspector_tab(admin, "Run")
    expect(admin.get_by_text("Task Progress")).to_be_visible()
    expect(admin.locator("text=completed").first).to_be_visible()
    for _ in range(60):  # memory is written asynchronously after completion
        if any(e["type"] == "memory_saved" for e in api_run(admin, rid)["events"]):
            break
        time.sleep(2)
    nav(admin, "Memory")
    expect(admin.get_by_text("commit messages").first).to_be_visible(timeout=30_000)
    admin.get_by_placeholder("Semantic search…").fill("how to write good git commit text")
    admin.keyboard.press("Enter")
    expect(admin.get_by_text("commit messages").first).to_be_visible()


def test_04_web_research_requires_approval_and_final_answer_is_cited(admin: Page):
    rid = start_run(admin, "What is the capital city of Australia? Answer in two sentences.", tools=True, memory=False)
    expect(admin.get_by_text("Human approval required")).to_be_visible(timeout=LONG)
    expect(admin.get_by_text(re.compile("Web search \\(DuckDuckGo\\)"))).to_be_visible()
    # the workflow canvas reflects the real pending approval: amber edge into the waiting agent, node awaiting
    waiting = admin.locator("[data-testid^=node-][data-status=awaiting]")
    expect(waiting).to_have_count(1)
    expect(admin.locator(".af-edge[data-state=approval]").first).to_be_visible()
    expect(admin.locator(".af-edge[data-state=approval] .af-edge-pulse").first).to_be_attached()
    run = wait_run(admin, rid, approve=lambda tool: tool == "web_search")
    assert run["status"] == "completed", run["error"]
    approved = [a for a in run["approvals"] if a["status"] == "approved"]
    assert approved and all(a["tool"] == "web_search" for a in approved)
    fa = [c for c in run["review"]["checks"] if c["name"] == "final_answer_citations"]
    assert fa and fa[0]["passed"], run["review"]["checks"]
    out = admin.locator("text=Sources").first
    expect(out).to_be_visible()
    assert re.search(r"\[\d+\]", run["final_output"].split("**Sources**")[0])
    links = admin.locator("a[href^='https://']")
    assert links.count() >= 1 and admin.locator("a[href^='http:']").count() == 0


def test_05_cancellation_from_the_ui(admin: Page):
    rid = start_run(admin, "Write a detailed 1500-word essay on the history of the printing press.")
    for _ in range(120):
        if api_run(admin, rid)["status"] == "running":
            break
        time.sleep(1)
    # a real running step animates its incoming edge: dashes plus travelling particles (motion: full)
    expect(admin.locator(".af-edge[data-state=running]").first).to_be_attached(timeout=60_000)
    expect(admin.locator("[data-testid=edge-particles]").first).to_be_attached()
    assert admin.locator(".af-edge[data-state=idle] [data-testid=edge-particles]").count() == 0
    # animation controls: Off stops every moving element, the state colours keep updating
    nav(admin, "Settings")
    admin.get_by_role("radio", name=re.compile("^Off")).click()
    assert admin.evaluate("document.documentElement.dataset.motion") == "off"
    nav(admin, "Workspace")
    expect(admin.locator(".af-edge[data-state=running]").first).to_be_attached()
    expect(admin.locator("[data-testid=edge-particles]")).to_have_count(0)
    nav(admin, "Settings")
    admin.get_by_role("radio", name=re.compile("^Full")).click()
    nav(admin, "Workspace")
    admin.get_by_role("button", name="Cancel run").click()
    run = wait_run(admin, rid, timeout=120)
    assert run["status"] == "cancelled"
    expect(admin.get_by_role("button", name="Run agents")).to_be_visible()


def test_06_account_isolation_between_two_browsers(admin: Page, browser: Browser):
    nav(admin, "Users")
    admin.get_by_placeholder("username").fill(BOB)
    admin.get_by_placeholder("initial password").fill(BOB_PW)
    admin.get_by_role("button", name="Add user").click()
    expect(admin.get_by_text(f"Created {BOB}").first).to_be_visible()
    admin_runs = admin.request.get(f"{BASE}/api/runs").json()
    assert admin_runs
    bob = context(browser, viewport={"width": 1280, "height": 800}).new_page()
    login(bob, BOB, BOB_PW)
    expect(bob.locator("aside")).to_contain_text("bob")
    expect(bob.locator("aside nav")).not_to_contain_text("Users")
    # no run yet: every connection is idle and nothing is animated
    expect(bob.locator(".af-edge").first).to_be_attached()
    assert bob.locator(".af-edge").count() == bob.locator(".af-edge[data-state=idle]").count()
    assert bob.locator("[data-testid=edge-particles]").count() == 0
    nav(bob, "History")
    expect(bob.get_by_text("commit messages")).to_have_count(0)
    nav(bob, "Memory")
    expect(bob.get_by_text("commit messages")).to_have_count(0)
    for r in admin_runs[:3]:  # direct URL access to another account's data is "not found"
        assert bob.request.get(f"{BASE}/api/runs/{r['id']}").status == 404
        assert bob.request.get(f"{BASE}/api/runs/{r['id']}/stream").status == 404
    assert bob.request.get(f"{BASE}/api/eval/summary").json()["runs"]["total"] == 0
    assert bob.request.put(f"{BASE}/api/agents/research", data={"tool": "run_python"}).status == 403
    bob.context.close()


def test_07_restart_recovery_seen_in_the_ui(admin: Page, stack: Stack):
    rid = start_run(admin, "Compare tea and coffee for a morning routine in a short structured answer.", memory=False)
    for _ in range(300):
        run = api_run(admin, rid)
        if run["status"] == "running" and any(s["status"] == "done" for s in run["plan"]):
            break
        assert run["status"] not in ("failed", "completed"), run
        time.sleep(1)
    stack.kill_api()                       # backend dies mid-run
    time.sleep(3)
    stack.start_api()                      # resumes from the LangGraph checkpoint
    run = wait_run(admin, rid)
    assert run["status"] == "completed", run["error"]
    assert [e["type"] for e in run["events"]].count("plan") == 1, "no re-planning after recovery"
    assert "run_recovered" in [e["type"] for e in run["events"]]
    # the open page reconnects its event stream on its own and shows the result
    expect(admin.locator("[data-testid=node-output]")).to_have_attribute("data-status", "done", timeout=60_000)
    inspector_tab(admin, "Run")
    expect(admin.locator("text=Recovered after restart").first).to_be_visible(timeout=60_000)
    expect(admin.locator("text=completed").first).to_be_visible()


@pytest.mark.parametrize("width,height", [(390, 844), (820, 1180), (1440, 900)])
def test_08_responsive_layout_has_no_horizontal_overflow(admin: Page, width: int, height: int):
    admin.set_viewport_size({"width": width, "height": height})
    for view in ("Workspace", "Agents", "History", "Memory", "Evaluation", "Settings", "Users"):
        if width < 768:
            admin.get_by_role("button", name="Open menu").click()
            expect(admin.locator("aside")).to_be_in_viewport()
        nav(admin, view)
        if width < 768:  # the drawer closes after navigating and does not cover the page
            expect(admin.locator("aside")).not_to_be_in_viewport()
        admin.wait_for_timeout(900)
        overflow = admin.evaluate("""() => Math.max(document.documentElement.scrollWidth - document.documentElement.clientWidth,
            ...[...document.querySelectorAll('main, main > div')].map((e) => e.scrollWidth - e.clientWidth))""")
        admin.screenshot(path=str(SHOTS / f"{width}_{view.split()[0].lower()}.png"), full_page=False)
        assert overflow <= 1, f"{view} overflows horizontally by {overflow}px at {width}px"
        if view == "Workspace":
            canvas = admin.locator("[data-testid=flow-canvas]").bounding_box()
            assert canvas and canvas["width"] <= width and canvas["height"] >= 300, canvas
            # the whole graph is fitted into the canvas (output node inside its box)
            out = admin.locator("[data-testid=node-output]").bounding_box()
            assert out and out["x"] >= canvas["x"] - 1 and out["x"] + out["width"] <= canvas["x"] + canvas["width"] + 1, (out, canvas)
            assert (admin.locator(".react-flow__minimap").count() > 0) == (canvas["width"] >= 640)
    admin.set_viewport_size({"width": 1440, "height": 900})


def test_09_intro_plays_once_per_session_and_is_skippable(browser: Browser):
    ctx = context(browser, intro=True)
    page = ctx.new_page()
    page.goto(BASE)
    intro = page.get_by_test_id("intro")
    expect(intro).to_be_visible()
    page.wait_for_timeout(1700)
    page.screenshot(path=str(SHOTS / "intro.png"))
    page.get_by_role("button", name="Skip intro").click()
    expect(intro).to_have_count(0, timeout=3000)
    expect(page.get_by_role("button", name="Sign in")).to_be_visible()
    page.screenshot(path=str(SHOTS / "1440_login.png"))
    page.reload()                                   # same browser session: not again
    page.wait_for_timeout(500)
    expect(intro).to_have_count(0)
    other = ctx.new_page()                          # sessionStorage is per tab: a new tab is a new session
    other.goto(BASE)
    expect(other.get_by_test_id("intro")).to_be_visible()
    expect(other.get_by_test_id("intro")).to_have_count(0, timeout=6000)  # ends by itself in under 4 s + exit
    ctx.close()
    m = context(browser, viewport={"width": 390, "height": 844}).new_page()
    m.goto(BASE)
    expect(m.get_by_role("button", name="Sign in")).to_be_visible()
    m.wait_for_timeout(700)
    m.screenshot(path=str(SHOTS / "390_login.png"))
    assert m.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 1
    m.context.close()


def test_10_reduced_motion_preference_is_respected(browser: Browser):
    ctx = context(browser, intro=True, reduced_motion="reduce")
    page = ctx.new_page()
    page.goto(BASE)
    expect(page.get_by_role("button", name="Sign in")).to_be_visible()
    expect(page.get_by_test_id("intro")).to_have_count(0)      # no intro with reduce-motion
    assert page.evaluate("document.documentElement.dataset.motion") == "reduced"
    login(page, ADMIN, ADMIN_PW)
    expect(page.locator(".af-edge").first).to_be_attached()
    assert page.locator("[data-testid=edge-particles]").count() == 0
    # looping CSS animations are paused in reduced mode
    state = page.evaluate("getComputedStyle(document.querySelector('.af-backdrop')).animationPlayState")
    assert state == "paused", state
    # hidden tab pauses everything (visibility change is simulated through the real event)
    page.evaluate("""() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true });
                            document.dispatchEvent(new Event('visibilitychange')) }""")
    assert page.evaluate("document.documentElement.hasAttribute('data-paused')")
    ctx.close()
