"""Calculator, deterministic validation, evidence-based decisions, idempotent tools, deadlines, memory."""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

from tests.conftest import http_session
import pytest

from app import config
from tests.test_integration import _agents, needs_ollama, wait_for, windows_only


# ------------------------------------------------------------------ calculator
def test_calculator_evaluates_and_rejects():
    from app.calc import CalcError, evaluate, run_calculations
    assert evaluate("(180 - 90) / 90 * 100") == 100
    assert evaluate("1,200 × 15%") == 180
    assert round(evaluate("24 / 144 * 100"), 2) == 16.67
    assert evaluate("sqrt(16) + 2^3") == 12
    for bad in ["__import__('os')", "open('x')", "9**9**9", "a + 1", "1/0", "[1]*10**9", "().__class__", "x" * 400]:
        with pytest.raises(CalcError):
            evaluate(bad)
    out = run_calculations([{"label": "ok", "expression": "2+2"}, {"label": "bad", "expression": "os.system('x')"}])
    assert out[0]["ok"] and out[0]["display"] == "4" and not out[1]["ok"]


# ------------------------------------------------------------------ deterministic validation
def test_constraint_extraction_and_checks():
    from app.validators import check_constraints, extract_constraints
    task = ("Write a product description for a waterproof speaker in under 80 words. "
            "It must mention 'waterproof' and 'battery life'.")
    cons = extract_constraints(task)
    good = check_constraints(cons, "A rugged waterproof speaker with 12 hours of battery life.")
    assert all(c["passed"] for c in good) and {c["name"] for c in good} >= {"word_limit", "mentions 'battery life'"}
    bad = {c["name"]: c for c in check_constraints(cons, "A waterproof speaker. " * 30)}
    assert not bad["word_limit"]["passed"] and not bad["mentions 'battery life'"]["passed"]
    email = check_constraints(extract_constraints("Start with a line beginning 'Subject:' and keep it under 150 words."),
                              "**Subject:** Delay\n\nDear client, we apologise.")
    assert all(c["passed"] for c in email)
    js = check_constraints(extract_constraints("Return the result as JSON."), '```json\n{"a": 1}\n```')
    assert js[0]["name"] == "valid_json" and js[0]["passed"]
    fn = check_constraints(extract_constraints("Write a Python function `fizzbuzz(n)`."), "text", ["def fizzbuzz(n):\n    return []"])
    assert fn[0]["passed"]
    paras = check_constraints(extract_constraints("In two short paragraphs, explain X."),
                              "Para one has enough words in it to count as a paragraph.\n\nPara two also has enough words to count here.")
    assert paras[0]["passed"]


def test_equation_and_calculation_usage_checks():
    from app.validators import check_calculations_used, check_equations
    wrong = check_equations("Growth was ((150 - 120) / 120) * 100 = 25%, and 144 - 120 = 108.")
    assert not wrong[0]["passed"] and "144 - 120 = 108" in wrong[0]["detail"]
    assert check_equations("(180 - 90) / 90 * 100 = 100%")[0]["passed"]
    assert check_equations("No arithmetic here.") == []
    calcs = [{"label": "saving", "expression": "12*12-120", "value": 24, "display": "24", "ok": True},
             {"label": "pct", "expression": "24/144*100", "value": 16.666, "display": "16.666", "ok": True}]
    assert check_calculations_used(calcs, "You save $24, a 16.67% discount.")[0]["passed"]
    assert not check_calculations_used(calcs, "You save $108, an 83% discount.")[0]["passed"]


def test_reviewer_decision_uses_measurable_evidence():
    from app.graph import decide
    crit_ok = [{"verified": True}]
    crit_no = [{"verified": False}]
    failing = [{"name": "word_limit", "passed": False, "measurable": True}]
    passing = [{"name": "word_limit", "passed": True, "measurable": True}]
    advisory = [{"name": "covers_task_terms", "passed": False, "advisory": True}]
    assert decide(failing, crit_ok, True)[0] is False                      # model approval cannot override a failed check
    assert decide(passing, crit_no, True)[0] is True                       # measured pass + model approval
    assert decide(passing, crit_ok, False)[0] is True                      # measured pass + verified criterion
    assert decide(passing, crit_no, False)[0] is False                     # nothing supports it
    assert decide(advisory, crit_no, True)[0] is False                     # no measurable checks: need evidence
    assert decide(advisory, crit_ok, True)[0] is True                      # advisory failures never block
    static = [{"name": "defines fizzbuzz()", "passed": True, "measurable": False}]
    assert decide(static, crit_no, True)[0] is False                       # static code checks alone never approve


def test_reviewer_catches_wrong_arithmetic_and_word_limits():
    from app.graph import automated_checks
    task = "A plan costs $12/month or $120/year. How much is saved per year? Answer in under 30 words."
    results = [{"step": 0, "agent": "analysis", "tool": None,
                "calculations": [{"label": "saving", "expression": "12*12-120", "value": 24, "display": "24", "ok": True}]}]
    checks = {c["name"]: c for c in automated_checks(task, "Paying yearly saves $120 - $12 = $108 per year.", results)}
    # "120 - 12 = 108" is valid arithmetic but answers the wrong question: only the calculator check catches it
    assert checks["arithmetic_correct"]["passed"]
    assert not checks["uses_computed_values"]["passed"] and "saving = 24" in checks["uses_computed_values"]["detail"]


@windows_only
def test_agent_tests_run_with_code_in_sandbox(client):
    from app.tools import execute_tool
    ok = execute_tool("run_python", {"code": "def sq(x):\n    return x * x", "tests": "assert sq(3) == 9"})
    assert ok["tests_run"] and ok["tests_passed"]
    bad = execute_tool("run_python", {"code": "def sq(x):\n    return x + x", "tests": "assert sq(3) == 9"})
    assert bad["tests_run"] and not bad["tests_passed"] and "AssertionError" in bad["stderr"]


# ------------------------------------------------------------------ duplicate tool actions
def _approval_graph(monkeypatch, rid, counter):
    import sqlite3
    from langgraph.checkpoint.sqlite import SqliteSaver
    from app import db, graph
    from app.context import REGISTRY, RunContext

    def fake(ctx, agent_id, user, schema, step=None, validate=None):
        if agent_id == "supervisor":
            return {"goal": "g", "steps": [{"agent": "research", "instruction": "Look up facts",
                                            "depends_on": [], "success_criteria": "facts"}]}
        return {"summary": "s", "content": "Researched content that is long enough.", "search_query": "x"}

    def fake_tool(tool, payload):
        counter.append(payload)
        return {"ok": True, "query": "x", "pages": []}
    monkeypatch.setattr(graph, "_llm", fake)
    monkeypatch.setattr(graph, "execute_tool", fake_tool)
    db.insert("runs", {"id": rid, "task": "t", "status": "running", "model": "m", "created_at": time.time()})
    ctx = RunContext(rid, "m", _agents(), {"enable_tools": True})
    REGISTRY[rid] = ctx
    return graph.build_graph(ctx, SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False))), ctx


@pytest.mark.parametrize("prior_status,expect_runs,expect_status", [
    (None, 1, "executed"), ("executed", 0, "executed"), ("started", 0, "error")])
def test_tool_actions_execute_at_most_once(client, monkeypatch, prior_status, expect_runs, expect_status):
    from langgraph.types import Command
    from app import actions, db
    from app.context import REGISTRY
    calls: list = []
    rid = f"dup{prior_status}"
    g, ctx = _approval_graph(monkeypatch, rid, calls)
    cfg = {"configurable": {"thread_id": rid}}
    list(g.stream({"run_id": rid, "task": "t"}, cfg, stream_mode="updates"))
    action = g.get_state(cfg).values["pending"]["0"]
    db.insert("approvals", {"id": f"ap{rid}", "run_id": rid, "agent": action["agent"], "tool": action["tool"],
                            "payload": action, "status": "approved", "created_at": time.time()})  # the human approval
    if prior_status:  # simulate an execution recorded (or interrupted) before a restart
        key = actions.action_key(rid, action)
        actions.claim(key, rid, action)
        if prior_status == "executed":
            actions.finish(key, "executed", {"ok": True, "query": "x", "pages": [], "recorded": True})
    list(g.stream(Command(resume={"approved": True}), cfg, stream_mode="updates"))
    res = g.get_state(cfg).values["results"]["0"]["tool"]
    assert len(calls) == expect_runs and res["status"] == expect_status
    assert db.query_one("SELECT COUNT(*) AS n FROM tool_actions WHERE run_id=?", (rid,))["n"] == 1
    REGISTRY.pop(rid)


# ------------------------------------------------------------------ deadlines
def test_deadline_is_persisted_paused_and_enforced(client):
    from app import db
    from app.context import LimitExceeded, RunContext
    rid = "deadline1"
    db.insert("runs", {"id": rid, "task": "t", "status": "running", "model": "m", "created_at": time.time()})
    ctx = RunContext(rid, "m", {}, {})
    ctx.start_clock()
    row = db.query_one("SELECT deadline_at FROM runs WHERE id=?", (rid,))
    assert abs(row["deadline_at"] - (time.time() + config.MAX_RUN_SECONDS)) < 5
    ctx.pause_clock()
    time.sleep(1.1)
    ctx.resume_clock()
    assert db.query_one("SELECT deadline_at FROM runs WHERE id=?", (rid,))["deadline_at"] >= row["deadline_at"] + 1
    restored = RunContext(rid, "m", {}, {}, deadline_at=time.time() - 1)  # as rebuilt after a restart
    with pytest.raises(LimitExceeded):
        restored.check()


def test_recovered_run_past_deadline_fails_instead_of_restarting_clock(client):
    from app import db
    from app.runner import MANAGER, REGISTRY
    from app.context import RunContext
    rid = "deadline2"
    db.insert("runs", {"id": rid, "task": "t", "status": "queued", "model": config.DEFAULT_MODEL,
                       "created_at": time.time() - 5000, "started_at": time.time() - 5000,
                       "deadline_at": time.time() - 10, "options": {"agents": _agents()}})
    REGISTRY[rid] = RunContext(rid, config.DEFAULT_MODEL, _agents(), {}, deadline_at=time.time() - 10)
    MANAGER._execute(rid, {"recover": True})
    run = MANAGER.get_run(rid)
    assert run["status"] == "failed" and "deadline" in run["error"]


# ------------------------------------------------------------------ memory
@needs_ollama
def test_memory_falls_back_to_sqlite_when_qdrant_is_down(client, monkeypatch):
    from app import memory
    m = memory.remember(kind="note", task="Best way to brew green tea", content="Use 80°C water for 2 minutes.")
    monkeypatch.setattr(config, "QDRANT_URL", "http://127.0.0.1:1")  # nothing listens here
    monkeypatch.setitem(memory.STATE, "qdrant", False)
    hits, backend = memory.recall("how to brew green tea", min_score=0.3)
    assert backend == "sqlite" and hits and hits[0]["id"] == m["id"]
    monkeypatch.undo()
    memory.delete(m["id"])


@needs_ollama
def test_memory_persists_and_is_recalled_after_restart(tmp_path):
    """Real run stores memory -> backend AND Qdrant are killed -> fresh processes recall it for a similar task."""
    port, qport = 8798, 6363
    env = {**os.environ, "AGENTFLOW_DB": str(tmp_path / "m.db"), "AGENTFLOW_CHECKPOINT_DB": str(tmp_path / "mc.db"),
           "AGENTFLOW_QDRANT_URL": f"http://127.0.0.1:{qport}", "AGENTFLOW_QDRANT_STORAGE": str(tmp_path / "q"),
           "AGENTFLOW_QDRANT_COLLECTION": "persist_test", "AGENTFLOW_CODE_EXECUTION": "0",
           "AGENTFLOW_MAX_PLAN_STEPS": "2", "AGENTFLOW_MAX_REVISIONS": "0", "AGENTFLOW_MEMORY_MIN_SCORE": "0.5"}
    backend = Path(__file__).resolve().parent.parent
    base = f"http://127.0.0.1:{port}"

    def up():
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                             cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(80):
            try:
                if httpx.get(f"{base}/api/auth/status", timeout=2).status_code == 200 and \
                        http_session(base).get("/api/health").json()["memory"]["qdrant"]:
                    return p
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        p.kill()
        raise AssertionError("backend/qdrant did not start")

    def kill_all(p):
        p.kill()
        p.wait(10)
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              f"(Get-NetTCPConnection -LocalPort {qport} -State Listen -ErrorAction SilentlyContinue).OwningProcess"],
                             capture_output=True, text=True).stdout.split()
        for pid in out:
            subprocess.run(["taskkill", "/F", "/PID", pid], capture_output=True)
        time.sleep(1)

    p = up()
    S = http_session(base)
    try:
        rid = S.post(f"/api/runs", json={"task": "Give three tips for keeping houseplants healthy in winter.",
                                                   "enable_tools": False}).json()["id"]
        for _ in range(400):
            run = S.get(f"/api/runs/{rid}").json()
            if any(e["type"] in ("memory_saved", "memory_error") for e in run["events"]) or run["status"] == "failed":
                break
            time.sleep(1)
        assert any(e["type"] == "memory_saved" for e in run["events"]), [e["type"] for e in run["events"]]
        kill_all(p)                                   # both processes gone; only disk remains
        p = up()
        S = http_session(base)
        found = S.get(f"/api/memories", params={"q": "winter care for indoor plants"}).json()
        assert found["backend"] == "qdrant" and found["items"] and found["items"][0]["run_id"] == rid
        rid2 = S.post(f"/api/runs", json={"task": "How should I look after my indoor plants during winter?",
                                                    "enable_tools": False}).json()["id"]
        for _ in range(120):
            ev = [e for e in S.get(f"/api/runs/{rid2}").json()["events"] if e["type"] == "memory_recall"]
            if ev:
                break
            time.sleep(1)
        assert ev and ev[0]["data"]["backend"] == "qdrant" and any(i["id"] for i in ev[0]["data"]["items"])
        S.post(f"/api/runs/{rid2}/cancel")
    finally:
        kill_all(p)


# ------------------------------------------------------------------ real model with calculator
@needs_ollama
def test_analysis_agent_uses_calculator_with_real_model(client):
    r = client.post("/api/runs", json={"task": "Revenue was 120 in Q1 and 180 in Q2. What was the percentage increase "
                                               "from Q1 to Q2? Answer in under 60 words.", "enable_tools": False,
                                       "use_memory": False})
    run = wait_for(client, r.json()["id"], {"completed", "failed"})
    assert run["status"] == "completed", run["error"]
    calc_events = [e for e in run["events"] if e["type"] == "tool_result" and e["data"].get("tool") == "calculator"]
    analysis = [x for x in run["results"] if x["agent"] == "analysis"]
    if analysis:  # the supervisor chose the analysis agent: the calculator must have been used
        assert calc_events and any(c["ok"] for c in calc_events[0]["data"]["result"])
    names = {c["name"] for c in run["review"]["checks"]}
    assert "word_limit" in names and run["review"]["decision_basis"]
