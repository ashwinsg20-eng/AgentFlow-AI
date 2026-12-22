"""Integration tests. Tests marked needs_ollama use the real local model (skipped if unavailable)."""
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

from tests.conftest import http_session
import pytest

from app import config


def ollama_ready() -> bool:
    try:
        tags = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=3).json()
        return any(m["name"] == config.DEFAULT_MODEL for m in tags.get("models", []))
    except Exception:
        return False


needs_ollama = pytest.mark.skipif(not ollama_ready(), reason="local Ollama model not available")
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="OS isolation implemented for Windows")


# ------------------------------------------------------------------ sandbox: policy + OS isolation
@pytest.mark.parametrize("code", [
    "import os\nos.listdir('.')", "import subprocess", "from socket import socket", "open('x.txt', 'w')",
    "eval('1+1')", "().__class__.__bases__[0].__subclasses__()", "__import__('os')", "getattr(int, 'real')",
])
def test_python_policy_blocks_dangerous_code(code):
    from app.tools import ToolRejected, validate_python
    with pytest.raises(ToolRejected):
        validate_python(code)


@windows_only
def test_os_isolation_probes_all_blocked(client):
    from app import isolation
    st = isolation.STATUS
    assert st["available"], st["reason"]
    assert st["mechanism"] == "appcontainer+job"
    for probe in ("read_app_db", "list_user_home", "write_outside_workdir", "loopback_network",
                  "internet_network", "spawn_process", "exceed_memory_limit"):
        assert st["probes"][probe].startswith("blocked"), (probe, st["probes"][probe])
    assert st["probes"]["write_workdir"] == "ALLOWED"


@windows_only
def test_sandbox_executes_and_enforces_limits(client):
    from app.tools import ToolRejected, run_python
    out = run_python("import math\nprint(sum(math.isqrt(i) for i in range(10)))")
    assert out["ok"] and out["stdout"].strip() == "16" and out["isolation"] == "appcontainer+job"
    out = run_python("while True:\n    pass", timeout_s=3)
    assert not out["ok"] and "Timed out" in out["stderr"]
    out = run_python("print(1/0)")
    assert not out["ok"] and "ZeroDivisionError" in out["stderr"]
    out = run_python("x = bytearray(600 * 1024 * 1024)\nprint(len(x))")  # above the 256 MB job limit
    assert not out["ok"] and "MemoryError" in out["stderr"]
    with pytest.raises(ToolRejected):
        run_python("import os")


def test_execution_disabled_without_isolation(client, monkeypatch):
    from app import isolation
    from app.tools import ExecutionUnavailable, run_python
    monkeypatch.setitem(isolation.STATUS, "available", False)
    monkeypatch.setitem(isolation.STATUS, "reason", "simulated: no isolation")
    with pytest.raises(ExecutionUnavailable):
        run_python("print(1)")


# ------------------------------------------------------------------ planning + review logic
class _Ctx:
    options = {"max_parallel": 2}


def test_plan_normalisation_repairs_dag():
    from app.graph import _normalise_plan
    raw = [
        {"agent": "research", "instruction": "Collect facts about X", "depends_on": [], "success_criteria": "facts"},
        {"agent": "analysis", "instruction": "Analyse trends of X", "depends_on": [5], "success_criteria": ""},
        {"agent": "analysis", "instruction": "Analyse trends of X", "depends_on": [], "success_criteria": ""},  # dup
        {"agent": "writing", "instruction": "Write the final report", "depends_on": [2], "success_criteria": "report"},
    ]
    plan, notes = _normalise_plan(raw, ["research", "coding", "analysis", "writing"], "Report on X", _Ctx())
    assert [s["agent"] for s in plan] == ["research", "analysis", "writing"]
    assert plan[1]["depends_on"] == []                       # invalid forward dependency removed
    assert plan[2]["depends_on"] == [0, 1]                    # final step converges all branches
    assert all(s["success_criteria"] for s in plan)
    assert any("duplicate" in n for n in notes)


def test_plan_normalisation_adds_coding_step_for_code_tasks():
    from app.graph import _normalise_plan
    raw = [{"agent": "writing", "instruction": "Explain the solution", "depends_on": [], "success_criteria": "x"}]
    plan, notes = _normalise_plan(raw, ["coding", "writing"], "Write a Python function to sort a list", _Ctx())
    assert [s["agent"] for s in plan] == ["coding", "writing"] and plan[1]["depends_on"] == [0]
    assert "added missing coding step" in notes


def test_evidence_verification_and_automated_checks():
    from app.graph import automated_checks, verify_evidence
    deliverable = "Binary search halves the search interval each step, giving O(log n) time.\n```python\ndef f(:\n```"
    assert verify_evidence("halves the search interval each step", [deliverable])
    assert not verify_evidence("uses a hash table for constant time", [deliverable])
    assert not verify_evidence("", [deliverable])
    checks = {c["name"]: c for c in automated_checks("Explain binary search time complexity", deliverable, [])}
    assert checks["non_empty"]["passed"] and checks["covers_task_terms"]["passed"]
    assert not checks["python_syntax"]["passed"]
    meta = {c["name"]: c for c in automated_checks("Explain X", "I will gather details about X and then write.", [])}
    assert not meta["not_a_plan"]["passed"]


def test_merge_reducer():
    from app.graph import merge
    assert merge({"0": 1, "1": 2}, {"1": None, "2": 3}) == {"0": 1, "2": 3}


# ------------------------------------------------------------------ orchestration mechanics
def _stub_llm(delay: float, log: list):
    """Test double for the LLM call so scheduling can be measured deterministically."""
    def fake(ctx, agent_id, user, schema, step=None, validate=None):
        t0 = time.monotonic()
        if agent_id == "supervisor":
            return {"goal": "g", "steps": [
                {"agent": "research", "instruction": "Research part A", "depends_on": [], "success_criteria": "A"},
                {"agent": "analysis", "instruction": "Analyse part B", "depends_on": [], "success_criteria": "B"},
                {"agent": "writing", "instruction": "Combine A and B", "depends_on": [1, 2], "success_criteria": "C"}]}
        if "calculations" in schema.get("properties", {}):  # calculator phase of the analysis agent
            return {"calculations": []}
        time.sleep(delay)
        log.append((agent_id, t0, time.monotonic()))
        return {"summary": f"{agent_id} done", "content": f"Output from {agent_id} with enough text to pass checks."}
    return fake


def _agents():
    from app import db
    return {a["id"]: {**a, "enabled": a["id"] != "reviewer"} for a in db.query("SELECT * FROM agents")}


def test_dependency_aware_parallel_execution(client, monkeypatch):
    import sqlite3
    from langgraph.checkpoint.sqlite import SqliteSaver
    from app import db, graph
    from app.context import REGISTRY, RunContext
    log: list = []
    monkeypatch.setattr(graph, "_llm", _stub_llm(1.0, log))
    monkeypatch.setattr(RunContext, "parallel_limit", lambda self: (2, 9999))
    rid = "partest"
    db.insert("runs", {"id": rid, "task": "t", "status": "running", "model": "m", "created_at": time.time()})
    ctx = RunContext(rid, "m", _agents(), {"enable_tools": False})
    REGISTRY[rid] = ctx
    g = graph.build_graph(ctx, SqliteSaver(sqlite3.connect(":memory:", check_same_thread=False)))
    final = g.invoke({"run_id": rid, "task": "t"}, {"configurable": {"thread_id": rid}})
    spans = {a: (s, e) for a, s, e in log}
    (rs, re_), (as_, ae), (ws, _) = spans["research"], spans["analysis"], spans["writing"]
    assert min(re_, ae) > max(rs, as_), "independent steps must overlap in time"
    assert ws >= max(re_, ae), "dependent step must start after its dependencies"
    assert final["final_output"].startswith("Output from writing")
    REGISTRY.pop(rid)


def test_checkpoint_survives_new_process_connection(client, monkeypatch, tmp_path):
    """Interrupt at the approval gate, then resume using a brand-new SqliteSaver connection."""
    import sqlite3
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.types import Command
    from app import db, graph
    from app.context import REGISTRY, RunContext

    def fake(ctx, agent_id, user, schema, step=None, validate=None):
        if agent_id == "supervisor":
            return {"goal": "g", "steps": [{"agent": "research", "instruction": "Look up facts",
                                            "depends_on": [], "success_criteria": "facts"}]}
        return {"summary": "s", "content": "Some researched content that is long enough.", "search_query": "x"}
    monkeypatch.setattr(graph, "_llm", fake)
    rid = "cptest"
    db.insert("runs", {"id": rid, "task": "t", "status": "running", "model": "m", "created_at": time.time()})
    agents = _agents()
    ctx = RunContext(rid, "m", agents, {"enable_tools": True})
    REGISTRY[rid] = ctx
    path = str(tmp_path / "cp.db")
    cfg = {"configurable": {"thread_id": rid}}
    g1 = graph.build_graph(ctx, SqliteSaver(sqlite3.connect(path, check_same_thread=False)))
    chunks = list(g1.stream({"run_id": rid, "task": "t"}, cfg, stream_mode="updates"))
    assert any("__interrupt__" in c for c in chunks)
    # "restart": new connection, new graph object
    g2 = graph.build_graph(ctx, SqliteSaver(sqlite3.connect(path, check_same_thread=False)))
    snap = g2.get_state(cfg)
    assert any(t.interrupts for t in snap.tasks)
    final = None
    for _ in g2.stream(Command(resume={"approved": False, "reason": "test"}), cfg, stream_mode="updates"):
        pass
    final = g2.get_state(cfg).values
    assert final["results"]["0"]["tool"]["status"] == "rejected" and final["final_output"]
    REGISTRY.pop(rid)


# ------------------------------------------------------------------ API basics
def test_health(client):
    h = client.get("/api/health").json()
    assert h["status"] == "ok" and "free_ram_mb" in h and "sandbox" in h and "memory" in h


def test_agent_update_and_custom_agent_lifecycle(client):
    assert client.put("/api/agents/analysis", json={"temperature": 0.7}).json()["temperature"] == 0.7
    assert client.put("/api/agents/supervisor", json={"enabled": False}).status_code == 400
    r = client.post("/api/agents", json={"name": "Translator", "description": "Translates text",
                                         "system_prompt": "You translate text accurately."})
    assert r.status_code == 201
    assert client.delete("/api/agents/research").status_code == 400
    assert client.delete("/api/agents/translator").status_code == 204


def test_run_validation(client):
    assert client.post("/api/runs", json={"task": ""}).status_code == 422
    assert client.post("/api/runs", json={"task": "hi", "model": "nope:1b"}).status_code in (400, 503)


def test_benchmark_graders():
    from app.benchmark import SUITE, grade
    by = {t["name"]: t for t in SUITE}
    ok, score, _ = grade(by["quarterly_growth"], {"final_output": "Q4 grew the most: a 100% increase over Q3."})
    assert ok and score == 1.0
    ok, score, checks = grade(by["product_description"], {"final_output": "A waterproof speaker with long battery life. " * 15})
    assert not ok and 0 < score < 1


# ------------------------------------------------------------------ real model
def wait_for(client, run_id, statuses, timeout=600, on_approval=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        run = client.get(f"/api/runs/{run_id}").json()
        if run["status"] == "awaiting_approval" and on_approval:
            for ap in run["approvals"]:
                if ap["status"] == "pending":
                    on_approval(ap)
        if run["status"] in statuses:
            return run
        time.sleep(1)
    raise AssertionError(f"run {run_id} did not reach {statuses}; last status {run['status']}")


@needs_ollama
def test_memory_roundtrip_with_qdrant(client):
    from app import memory
    m = memory.remember(kind="note", task="How to compute compound interest in Python",
                        content="Use principal * (1 + rate) ** years.")
    assert m["indexed"] == 1, "memory should be indexed in Qdrant"
    hits, backend = memory.recall("python compound interest calculation", min_score=0.3)
    assert backend == "qdrant" and hits and hits[0]["id"] == m["id"]
    memory.delete(m["id"])


@needs_ollama
def test_end_to_end_run_with_real_model(client):
    """Real supervisor plan, workers, evidence-based reviewer, metrics recorded, memory stored."""
    def reject(ap):
        assert client.post(f"/api/approvals/{ap['id']}", json={"approved": False}).status_code == 200

    r = client.post("/api/runs", json={"task": "In two short paragraphs, explain what a binary search is "
                                               "and why it is faster than linear search.", "enable_tools": True})
    assert r.status_code == 201
    run = wait_for(client, r.json()["id"], {"completed", "failed"}, on_approval=reject)
    assert run["status"] == "completed", run["error"]
    assert all(s["status"] == "done" for s in run["plan"]) and len(run["results"]) == len(run["plan"])
    assert all("depends_on" in s and s["success_criteria"] for s in run["plan"])
    assert run["final_output"] and len(run["final_output"]) > 50
    review = run["review"]
    assert review and review["checks"] and isinstance(review["approved"], bool)
    assert len(review["criteria"]) >= 1 and all("answered" in c for c in review["criteria"])
    assert review["approved"] == (review["model_approved"]
                                  and all(c["passed"] for c in review["checks"] if not c.get("advisory"))
                                  and bool(review["criteria"]) and all(c["verified"] for c in review["criteria"]))
    types = [e["type"] for e in run["events"]]
    for t in ("run_started", "memory_recall", "plan", "schedule", "agent_start", "review", "final", "run_completed"):
        assert t in types, t
    summary = client.get("/api/eval/summary").json()
    assert summary["llm_calls"] >= run["llm_calls"] and any(a["agent"] == "supervisor" for a in summary["agents"])
    for _ in range(30):  # memory is stored asynchronously after completion
        if any(e["type"] == "memory_saved" for e in client.get(f"/api/runs/{run['id']}").json()["events"]):
            break
        time.sleep(1)
    else:
        raise AssertionError("memory was not stored")


@needs_ollama
def test_cancellation_stops_a_running_run(client):
    r = client.post("/api/runs", json={"task": "Write a detailed 1000-word essay about the history of computing.",
                                       "enable_tools": False, "use_memory": False})
    run_id = r.json()["id"]
    wait_for(client, run_id, {"running"}, timeout=60)
    time.sleep(2)
    assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200
    run = wait_for(client, run_id, {"cancelled", "failed", "completed"}, timeout=60)
    assert run["status"] == "cancelled"
    assert client.delete(f"/api/runs/{run_id}").status_code == 204


@needs_ollama
def test_restart_recovery_resumes_from_checkpoint(tmp_path):
    """Kill a real backend process mid-run, start a new one, and verify the run resumes and completes."""
    port = 8799
    env = {**os.environ, "AGENTFLOW_DB": str(tmp_path / "r.db"), "AGENTFLOW_CHECKPOINT_DB": str(tmp_path / "rc.db"),
           "AGENTFLOW_MEMORY": "0", "AGENTFLOW_CODE_EXECUTION": "0", "AGENTFLOW_PORT": str(port)}
    backend = Path(__file__).resolve().parent.parent
    cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)]
    base = f"http://127.0.0.1:{port}"

    def up():
        p = subprocess.Popen(cmd, cwd=backend, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                if httpx.get(f"{base}/api/auth/status", timeout=2).status_code == 200:
                    return p
            except httpx.HTTPError:
                time.sleep(0.5)
        p.kill()
        raise AssertionError("backend did not start")

    p = up()
    S = http_session(base)
    try:
        rid = S.post(f"/api/runs", json={"task": "Compare tea and coffee for a morning routine in a "
                                                            "short structured answer.", "enable_tools": False}).json()["id"]
        for _ in range(240):  # wait until the plan exists and at least one step finished (checkpointed)
            run = S.get(f"/api/runs/{rid}").json()
            if any(s["status"] == "done" for s in run["plan"]) and run["status"] == "running":
                break
            assert run["status"] not in ("failed", "completed"), run
            time.sleep(0.5)
        p.kill()
        p.wait(10)
        p = up()
        for _ in range(600):
            run = S.get(f"/api/runs/{rid}").json()
            if run["status"] in ("completed", "failed", "interrupted"):
                break
            time.sleep(1)
        types = [e["type"] for e in run["events"]]
        assert "run_recovered" in types
        assert run["status"] == "completed", run["error"]
        assert types.count("plan") == 1, "supervisor must not re-plan after recovery"
        assert run["final_output"]
    finally:
        p.kill()
