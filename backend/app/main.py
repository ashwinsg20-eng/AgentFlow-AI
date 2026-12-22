"""AgentFlow AI — FastAPI entry point."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import auth, benchmark, config, db, isolation, llm, memory, metrics
from .auth import current_user, require_admin
from .context import REGISTRY
from .runner import MANAGER, TERMINAL, free_ram_mb
from .tools import TOOLS

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    db.connect()
    benchmark.mark_interrupted()
    # Sandbox self-test and memory start-up run in the background; both degrade safely while pending.
    isolation.STATUS.update(available=False, reason="self-test running")
    threading.Thread(target=isolation.self_test, daemon=True, name="sandbox-selftest").start()
    if config.MEMORY_ENABLED:
        memory.init_async()
    MANAGER.start()
    yield
    memory.stop_qdrant()
    db.close()


app = FastAPI(title="AgentFlow AI", version="0.2.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=config.CORS_ORIGINS, allow_credentials=True,
                   allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Content-Type"])
User = Depends(current_user)
Admin = Depends(require_admin)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    # Cross-site request forgery: state-changing requests must come from our own origin (cookies are
    # also SameSite=Strict). Requests without an Origin header (curl, tests) carry no ambient browser cookies.
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        host = request.headers.get("host", "")
        if origin and origin not in config.CORS_ORIGINS and origin.split("://", 1)[-1] != host:
            return JSONResponse({"detail": "Cross-origin request refused"}, status_code=403)
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "no-referrer")
    resp.headers.setdefault("Cache-Control", "no-store")
    return resp


# ------------------------------------------------------------------ authentication
class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=256)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


class NewUser(Credentials):
    role: Literal["user", "admin"] = "user"


def _login_response(user: dict, request: Request, response: Response) -> dict:
    token = auth.create_session(user["id"], auth.client_ip(request), request.headers.get("user-agent", ""))
    auth.set_cookie(response, token)
    return {"user": auth.public(user)}


@app.get("/api/auth/status")
def auth_status(request: Request):
    u = auth.session_user(request.cookies.get(auth.COOKIE))
    return {"setup_required": auth.user_count() == 0, "user": auth.public(u) if u else None,
            "min_password_length": config.MIN_PASSWORD_LEN}


@app.post("/api/auth/setup")
def auth_setup(body: Credentials, request: Request, response: Response):
    """First run only: the first account becomes the administrator and owns all pre-existing data."""
    user = auth.setup_first_admin(body.username, body.password)
    if config.MEMORY_ENABLED:
        threading.Thread(target=lambda: _safe(memory.reindex_missing), daemon=True).start()
    return _login_response(user, request, response)


def _safe(fn):
    try:
        fn()
    except Exception as e:
        logging.getLogger("agentflow").warning("background task failed: %s", e)


@app.post("/api/auth/login")
def auth_login(body: Credentials, request: Request, response: Response):
    user = auth.login(body.username, body.password, auth.client_ip(request))
    return _login_response(user, request, response)


@app.post("/api/auth/logout")
def auth_logout(request: Request, response: Response):
    tok = request.cookies.get(auth.COOKIE)
    if tok:
        auth.revoke(tok)
    auth.clear_cookie(response)
    return {"ok": True}


@app.post("/api/auth/logout-all")
def auth_logout_all(response: Response, user: dict = User):
    auth.revoke_all(user["id"])
    auth.clear_cookie(response)
    return {"ok": True}


@app.post("/api/auth/password")
def auth_password(body: PasswordChange, request: Request, response: Response, user: dict = User):
    if not auth.verify_password(body.current_password, user["password_hash"]):
        raise HTTPException(400, "Current password is incorrect")
    auth.check_password_policy(body.new_password, user["username"])
    db.update("users", user["id"], {"password_hash": auth.hash_password(body.new_password)})
    auth.revoke_all(user["id"])  # every other session is signed out
    return _login_response(user, request, response)


@app.get("/api/users")
def list_users(_: dict = Admin):
    return [auth.public(u) for u in db.query("SELECT * FROM users ORDER BY created_at")]


@app.post("/api/users", status_code=201)
def create_user(body: NewUser, _: dict = Admin):
    return auth.public(auth.create_user(body.username, body.password, body.role))


@app.post("/api/users/{uid}/disable")
def disable_user(uid: str, admin: dict = Admin):
    if uid == admin["id"]:
        raise HTTPException(400, "You cannot disable your own account")
    if not db.query_one("SELECT id FROM users WHERE id=?", (uid,)):
        raise HTTPException(404, "User not found")
    db.update("users", uid, {"disabled": 1})
    auth.revoke_all(uid)
    return {"ok": True}


# ------------------------------------------------------------------ system
@app.get("/api/health")
def health(user: dict = User):
    try:
        models = llm.chat_models()
        ollama = True
    except Exception:
        models, ollama = [], False
    return {
        "status": "ok", "ollama": ollama, "ollama_url": config.OLLAMA_URL, "models": models,
        "default_model": config.DEFAULT_MODEL if config.DEFAULT_MODEL in models else (models[0] if models else None),
        "free_ram_mb": free_ram_mb(), "min_free_ram_mb": config.MIN_FREE_RAM_MB,
        "queue_depth": MANAGER.q.qsize(), "max_concurrent_runs": config.MAX_CONCURRENT_RUNS,
        "limits": {
            "max_plan_steps": config.MAX_PLAN_STEPS, "max_revisions": config.MAX_REVISIONS,
            "max_llm_retries": config.MAX_LLM_RETRIES, "max_llm_calls": config.MAX_LLM_CALLS,
            "max_run_seconds": config.MAX_RUN_SECONDS, "approval_timeout_s": config.APPROVAL_TIMEOUT_S,
        },
        "tools": TOOLS,
        "sandbox": isolation.STATUS,
        "memory": {**memory.STATE, "enabled": config.MEMORY_ENABLED,
                   "count": (db.query_one("SELECT COUNT(*) AS n FROM memories WHERE user_id=?", (user["id"],)) or {}).get("n", 0)},
        "presets": [{"id": k, **v, "available": v["model"] in models} for k, v in config.PRESETS.items()],
        "parallel": {"max_parallel_steps": config.MAX_PARALLEL_STEPS,
                     "ram_per_step_mb": config.RAM_PER_PARALLEL_STEP_MB, "ram_reserve_mb": config.RAM_RESERVE_MB},
    }


# ------------------------------------------------------------------ agents
class AgentUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=40)
    description: str | None = Field(None, max_length=300)
    system_prompt: str | None = Field(None, min_length=10, max_length=4000)
    model: str | None = None  # "" = use run default
    temperature: float | None = Field(None, ge=0, le=1.5)
    enabled: bool | None = None
    tool: Literal["run_python", "web_search", "wikipedia", "calculator", "none"] | None = None


class AgentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    description: str = Field("", max_length=300)
    system_prompt: str = Field(min_length=10, max_length=4000)
    model: str | None = None
    temperature: float = Field(0.4, ge=0, le=1.5)
    tool: Literal["run_python", "web_search", "wikipedia", "calculator", "none"] = "none"


def _check_model(model: str | None) -> None:
    if model and model not in llm.chat_models():
        raise HTTPException(400, f"Model '{model}' is not installed in Ollama")


@app.get("/api/agents")
def list_agents(_: dict = User):
    return db.query("SELECT * FROM agents ORDER BY position")


@app.put("/api/agents/{agent_id}")
def update_agent(agent_id: str, body: AgentUpdate, _: dict = Admin):
    agent = db.query_one("SELECT * FROM agents WHERE id=?", (agent_id,))
    if not agent:
        raise HTTPException(404, "Agent not found")
    fields = body.model_dump(exclude_unset=True)
    if "model" in fields:
        fields["model"] = fields["model"] or None
        _check_model(fields["model"])
    if "tool" in fields:
        if agent["kind"] != "worker":
            raise HTTPException(400, "Only worker agents can have tools")
        fields["tool"] = None if fields["tool"] == "none" else fields["tool"]
    if agent["kind"] == "supervisor" and fields.get("enabled") is False:
        raise HTTPException(400, "The supervisor cannot be disabled")
    if "enabled" in fields:
        fields["enabled"] = int(fields["enabled"])
    fields["updated_at"] = time.time()
    db.update("agents", agent_id, fields)
    return db.query_one("SELECT * FROM agents WHERE id=?", (agent_id,))


@app.post("/api/agents", status_code=201)
def create_agent(body: AgentCreate, _: dict = Admin):
    slug = re.sub(r"[^a-z0-9]+", "_", body.name.lower()).strip("_")[:24] or "agent"
    if db.query_one("SELECT id FROM agents WHERE id=?", (slug,)):
        raise HTTPException(409, f"An agent with id '{slug}' already exists")
    _check_model(body.model)
    pos = (db.query_one("SELECT MAX(position) AS p FROM agents") or {}).get("p") or 0
    db.insert("agents", {
        "id": slug, "name": body.name, "kind": "worker", "description": body.description,
        "system_prompt": body.system_prompt, "model": body.model or None,
        "temperature": body.temperature, "enabled": 1,
        "tool": None if body.tool == "none" else body.tool, "builtin": 0,
        "position": pos + 1, "updated_at": time.time(),
    })
    return db.query_one("SELECT * FROM agents WHERE id=?", (slug,))


@app.delete("/api/agents/{agent_id}", status_code=204)
def delete_agent(agent_id: str, _: dict = Admin):
    agent = db.query_one("SELECT * FROM agents WHERE id=?", (agent_id,))
    if not agent:
        raise HTTPException(404, "Agent not found")
    if agent["builtin"]:
        raise HTTPException(400, "Built-in agents can be disabled but not deleted")
    db.execute("DELETE FROM agents WHERE id=?", (agent_id,))


# ------------------------------------------------------------------ runs
class RunCreate(BaseModel):
    task: str = Field(min_length=1, max_length=4000)
    model: str | None = None
    enable_tools: bool = True
    use_memory: bool = True
    max_parallel: int | None = Field(None, ge=1, le=8)
    preset: Literal["fast", "quality"] | None = None


class Decision(BaseModel):
    approved: bool
    reason: str = Field("", max_length=500)


@app.post("/api/runs", status_code=201)
def create_run(body: RunCreate, user: dict = User):
    try:
        return MANAGER.create_run(body.task, None if body.preset else body.model, body.enable_tools, body.use_memory,
                                  body.max_parallel, user_id=user["id"], preset=body.preset)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.get("/api/runs")
def list_runs(limit: int = 50, status: str | None = None, q: str | None = None, user: dict = User):
    sql = ("SELECT id, task, status, model, llm_calls, created_at, started_at, finished_at, error, "
           "substr(final_output, 1, 240) AS preview FROM runs WHERE user_id=?")
    params: list = [user["id"]]
    if status:
        sql += " AND status=?"
        params.append(status)
    if q:
        sql += " AND task LIKE ?"
        params.append(f"%{q}%")
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(max(1, min(limit, 200)))
    return db.query(sql, tuple(params))


@app.get("/api/runs/{run_id}")
def get_run(run_id: str, user: dict = User):
    run = MANAGER.get_run(run_id, user["id"])
    if not run:
        raise HTTPException(404, "Run not found")
    run["events"] = db.query("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))
    run["approvals"] = db.query("SELECT * FROM approvals WHERE run_id=? ORDER BY created_at", (run_id,))
    return run


@app.post("/api/runs/{run_id}/cancel")
def cancel_run(run_id: str, user: dict = User):
    try:
        return MANAGER.cancel(run_id, user["id"])
    except KeyError:
        raise HTTPException(404, "Run not found")


@app.delete("/api/runs/{run_id}", status_code=204)
def delete_run(run_id: str, user: dict = User):
    try:
        MANAGER.delete(run_id, user["id"])
    except KeyError:
        raise HTTPException(404, "Run not found")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/runs/{run_id}/stream")
async def stream_run(run_id: str, request: Request, after: int = 0, user: dict = User):
    """Server-sent events: persisted log events, run snapshots and live token output (owner only)."""
    uid = user["id"]
    if not MANAGER.get_run(run_id, uid):
        raise HTTPException(404, "Run not found")
    header = request.headers.get("last-event-id")
    if header and header.isdigit():
        after = max(after, int(header))

    def sse(event: str, data, eid: int | None = None) -> str:
        head = f"id: {eid}\n" if eid is not None else ""
        return f"{head}event: {event}\ndata: {json.dumps(data, default=str)}\n\n"

    async def gen():
        last, live_ver, snap_status, ticks = after, -1, None, 0
        yield sse("run", MANAGER.get_run(run_id, uid))
        while True:
            if await request.is_disconnected():
                return
            rows = db.query("SELECT * FROM events WHERE run_id=? AND id>? ORDER BY id LIMIT 300", (run_id, last))
            for r in rows:
                last = r["id"]
                yield sse("log", r, r["id"])
            run = MANAGER.get_run(run_id, uid)
            if run is None:
                yield sse("end", {"reason": "deleted"})
                return
            if rows or run["status"] != snap_status:
                snap_status = run["status"]
                yield sse("run", run)
            ctx = REGISTRY.get(run_id)
            if ctx:
                ver, streams = ctx.live_snapshot()
                if ver != live_ver:
                    live_ver = ver
                    yield sse("live", {"streams": streams})
            if ticks % 40 == 0 and not auth.session_user(request.cookies.get(auth.COOKIE)):
                yield sse("end", {"reason": "signed out"})  # logout / revocation ends open streams
                return
            if run["status"] in TERMINAL and not rows:
                yield sse("end", {"status": run["status"]})
                return
            ticks += 1
            if ticks % 20 == 0:  # heartbeat every ~5 s: lets the browser detect a silently dead connection
                yield sse("ping", {"t": time.time()})
            await asyncio.sleep(0.25)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/approvals")
def list_approvals(status: str = "pending", user: dict = User):
    return db.query(
        "SELECT a.*, r.task FROM approvals a JOIN runs r ON r.id=a.run_id WHERE a.status=? AND r.user_id=? "
        "ORDER BY a.created_at DESC", (status, user["id"]))


@app.post("/api/approvals/{approval_id}")
def decide(approval_id: str, body: Decision, user: dict = User):
    try:
        return MANAGER.decide(approval_id, body.approved, body.reason, user_id=user["id"])
    except KeyError:
        raise HTTPException(404, "Approval not found")
    except ValueError as e:
        raise HTTPException(409, str(e))


# ------------------------------------------------------------------ evaluation & benchmarks
class BenchmarkCreate(BaseModel):
    model: str | None = None
    categories: list[Literal["research", "coding", "analysis", "writing"]] | None = None
    max_parallel: int | None = Field(None, ge=1, le=8)
    suite: Literal["core", "holdout"] = "core"


@app.get("/api/eval/summary")
def eval_summary(days: float = 30, origin: Literal["all", "user", "benchmark"] = "all", user: dict = User):
    return metrics.summary(days, None if origin == "all" else origin, user_id=user["id"])


@app.get("/api/benchmarks")
def list_benchmarks(user: dict = User):
    rows = db.query("SELECT * FROM benchmarks WHERE user_id=? ORDER BY created_at DESC LIMIT 20", (user["id"],))
    for b in rows:
        if b["status"] == "running":
            b["summary"] = benchmark.summarise(b["id"])
    return rows


@app.get("/api/benchmarks/suite")
def benchmark_suite(_: dict = User):
    return [{"suite": sname, "category": t["category"], "name": t["name"], "task": t["task"],
             "checks": [c[0] for c in t["checks"]]} for sname, suite in benchmark.SUITES.items() for t in suite]


@app.post("/api/benchmarks", status_code=201)
def start_benchmark(body: BenchmarkCreate, user: dict = User):
    try:
        return benchmark.start(MANAGER, body.model, body.categories, body.max_parallel, user_id=user["id"],
                               suite=body.suite)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/benchmarks/{bid}")
def get_benchmark(bid: str, user: dict = User):
    b = benchmark.get(bid, user["id"])
    if not b:
        raise HTTPException(404, "Benchmark not found")
    return b


# ------------------------------------------------------------------ memory & sandbox
@app.get("/api/memories")
def list_memories(q: str | None = None, limit: int = 100, user: dict = User):
    if q:
        try:
            items, backend = memory.recall(q[:500], top_k=min(limit, 20), min_score=0.0, user_id=user["id"])
        except Exception as e:
            raise HTTPException(503, f"Memory search unavailable: {e}")
        return {"backend": backend, "items": items}
    items = db.query("SELECT id, kind, agent, task, content, score, run_id, created_at, indexed FROM memories "
                     "WHERE user_id=? ORDER BY created_at DESC LIMIT ?", (user["id"], max(1, min(limit, 500))))
    return {"backend": "sqlite", "items": items}


@app.delete("/api/memories/{mid}", status_code=204)
def delete_memory(mid: str, user: dict = User):
    m = memory.get(mid)
    if not m or m.get("user_id") != user["id"]:
        raise HTTPException(404, "Memory not found")
    memory.delete(mid)


@app.post("/api/system/sandbox/selftest")
def sandbox_selftest(_: dict = Admin):
    return isolation.self_test()
