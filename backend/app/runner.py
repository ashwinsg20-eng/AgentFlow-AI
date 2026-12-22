"""Run scheduling, persistent checkpoints, restart recovery, approvals, cancellation and memory."""
from __future__ import annotations

import logging
import queue
import sqlite3
import threading
import time
import uuid
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from . import config, db, llm, memory
from .context import REGISTRY, LimitExceeded, RunContext
from .graph import build_graph
from .llm import Cancelled
from .sysinfo import free_ram_mb, keep_awake  # noqa: F401  (free_ram_mb re-exported for main.py)

log = logging.getLogger("agentflow.runner")
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}

config.CHECKPOINT_DB.parent.mkdir(parents=True, exist_ok=True)
_cp_conn = sqlite3.connect(str(config.CHECKPOINT_DB), check_same_thread=False)
_cp_conn.execute("PRAGMA journal_mode=WAL")
CHECKPOINTER = SqliteSaver(_cp_conn)  # LangGraph state survives restarts
CHECKPOINTER.setup()


def _event(run_id: str, type_: str, message: str, data: dict | None = None) -> None:
    db.insert("events", {"run_id": run_id, "ts": time.time(), "type": type_, "agent": None,
                         "message": message, "data": data or {}})


class RunManager:
    def __init__(self) -> None:
        self.q: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.lock = threading.RLock()
        self.timers: dict[str, threading.Timer] = {}
        self.threads: list[threading.Thread] = []

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self._recover()
        for n in range(config.MAX_CONCURRENT_RUNS):
            t = threading.Thread(target=self._loop, name=f"run-worker-{n}", daemon=True)
            t.start()
            self.threads.append(t)

    def _recover(self) -> None:
        """Resume unfinished runs from their last LangGraph checkpoint."""
        now = time.time()
        for r in db.query("SELECT * FROM runs WHERE status NOT IN ('completed','failed','cancelled','interrupted') "
                          "ORDER BY created_at"):
            agents = (r.get("options") or {}).get("agents")
            if not agents:  # created by a version without persisted agent snapshots
                db.update("runs", r["id"], {"status": "interrupted", "finished_at": now,
                                            "error": "Server restarted; run predates checkpoint recovery"})
                continue
            ctx = RunContext(r["id"], r["model"], agents, r["options"], r.get("plan") or [],
                             r.get("results") or [], r.get("llm_calls") or 0,
                             deadline_at=r.get("deadline_at"), paused_at=r.get("paused_at"))
            REGISTRY[r["id"]] = ctx
            if ctx.deadline_at is None and r.get("started_at"):  # run started before deadlines were persisted
                ctx.deadline_at = r["started_at"] + config.MAX_RUN_SECONDS
            if r["status"] == "awaiting_approval":
                pending = db.query("SELECT * FROM approvals WHERE run_id=? AND status='pending'", (r["id"],))
                if not pending:
                    self.q.put((r["id"], {"recover": True}))
                for ap in pending:
                    remaining = max(5.0, ap["created_at"] + config.APPROVAL_TIMEOUT_S - now)
                    self._arm_timer(ap["id"], remaining)
                ctx.emit("run_recovered", "Recovered after restart; waiting for approval")
            else:
                db.update("runs", r["id"], {"status": "queued"})
                ctx.emit("run_recovered", "Recovered after restart; resuming from last checkpoint")
                self.q.put((r["id"], {"recover": True}))
        db.execute("UPDATE approvals SET status='expired', decided_at=? WHERE status='pending' AND run_id IN "
                   "(SELECT id FROM runs WHERE status IN ('completed','failed','cancelled','interrupted'))", (now,))

    def _loop(self) -> None:
        while True:
            run_id, job = self.q.get()
            keep_awake(True)  # system sleep would otherwise eat the run's wall-clock deadline
            try:
                self._execute(run_id, job)
            except Exception:  # never let the worker thread die
                log.exception("unexpected error executing run %s", run_id)
            finally:
                if self.q.empty():
                    keep_awake(False)
                self.q.task_done()

    # ------------------------------------------------------------ API
    def create_run(self, task: str, model: str | None, enable_tools: bool, use_memory: bool = True,
                   max_parallel: int | None = None, origin: str = "user", user_id: str | None = None,
                   preset: str | None = None) -> dict:
        task = task.strip()
        if not task:
            raise ValueError("Task must not be empty")
        if len(task) > 4000:
            raise ValueError("Task is too long (max 4000 characters)")
        try:
            installed = llm.chat_models()
        except Exception as e:
            raise RuntimeError(f"Ollama is not reachable at {config.OLLAMA_URL}: {e}") from e
        if preset:
            if preset not in config.PRESETS:
                raise ValueError(f"Unknown preset '{preset}'")
            model = config.PRESETS[preset]["model"]
            if model not in installed:
                raise ValueError(f"Preset '{preset}' needs model '{model}', which is not installed (no auto-download)")
        model = model or (config.DEFAULT_MODEL if config.DEFAULT_MODEL in installed else
                          (installed[0] if installed else None))
        if not model or model not in installed:
            raise ValueError(f"Model '{model}' is not installed locally. Installed: {installed}")
        agents = {a["id"]: a for a in db.query("SELECT * FROM agents ORDER BY position")}
        for a in agents.values():
            if a.get("model") and a["model"] not in installed:
                raise ValueError(f"Agent '{a['name']}' uses model '{a['model']}' which is not installed")
        if not any(a["kind"] == "worker" and a["enabled"] for a in agents.values()):
            raise ValueError("Enable at least one worker agent")
        run_id = uuid.uuid4().hex[:12]
        options = {"enable_tools": enable_tools, "use_memory": use_memory and config.MEMORY_ENABLED,
                   "max_parallel": max_parallel or config.MAX_PARALLEL_STEPS, "origin": origin, "agents": agents,
                   "preset": preset}
        db.insert("runs", {"id": run_id, "task": task, "status": "queued", "model": model,
                           "options": options, "created_at": time.time(), "user_id": user_id})
        ctx = RunContext(run_id, model, agents, options)
        REGISTRY[run_id] = ctx
        position = self.q.qsize()
        ctx.emit("run_queued", f"Queued ({position} ahead)" if position else "Queued", None, {"model": model})
        self.q.put((run_id, None))
        return self.get_run(run_id)

    def get_run(self, run_id: str, user_id: str | None = None) -> dict | None:
        """With user_id, a run owned by someone else is reported as not found (no existence leak)."""
        run = db.query_one("SELECT * FROM runs WHERE id=?", (run_id,))
        if run and user_id is not None and run.get("user_id") != user_id:
            return None
        if run and isinstance(run.get("options"), dict):
            run["options"] = {k: v for k, v in run["options"].items() if k != "agents"}
        return run

    def cancel(self, run_id: str, user_id: str | None = None) -> dict:
        run = self.get_run(run_id, user_id)
        if not run:
            raise KeyError(run_id)
        if run["status"] in TERMINAL:
            return run
        ctx = REGISTRY.get(run_id)
        if ctx:
            ctx.cancel.set()
        if run["status"] in ("queued", "awaiting_approval") or ctx is None:
            self._cancel_approvals(run_id)
            self._finish(run_id, "cancelled", "Cancelled by user")
        return self.get_run(run_id)

    def decide(self, approval_id: str, approved: bool, reason: str = "", user_id: str | None = None) -> dict:
        with self.lock:
            ap = db.query_one("SELECT * FROM approvals WHERE id=?", (approval_id,))
            if not ap or (user_id is not None and not self.get_run(ap["run_id"], user_id)):
                raise KeyError(approval_id)
            if ap["status"] != "pending":
                raise ValueError(f"Approval is already {ap['status']}")
            db.update("approvals", approval_id, {"status": "approved" if approved else "rejected",
                                                 "decided_at": time.time(), "decided_by": user_id})
            t = self.timers.pop(approval_id, None)
            if t:
                t.cancel()
        self._resume(ap["run_id"], approved, reason or ("approved" if approved else "rejected"), approval_id)
        return db.query_one("SELECT * FROM approvals WHERE id=?", (approval_id,))

    def delete(self, run_id: str, user_id: str | None = None) -> None:
        run = self.get_run(run_id, user_id)
        if not run:
            raise KeyError(run_id)
        if run["status"] not in TERMINAL:
            raise ValueError("Cancel the run before deleting it")
        for t in ("events", "approvals", "llm_calls", "tool_actions"):
            db.execute(f"DELETE FROM {t} WHERE run_id=?", (run_id,))
        db.execute("DELETE FROM runs WHERE id=?", (run_id,))
        self._drop_checkpoint(run_id)

    # ------------------------------------------------------------ internals
    def _drop_checkpoint(self, run_id: str) -> None:
        try:
            CHECKPOINTER.delete_thread(run_id)
        except Exception:
            log.warning("could not delete checkpoint for %s", run_id)

    def _arm_timer(self, approval_id: str, seconds: float) -> None:
        t = threading.Timer(seconds, self._expire, (approval_id,))
        t.daemon = True
        self.timers[approval_id] = t
        t.start()

    def _resume(self, run_id: str, approved: bool, reason: str, approval_id: str) -> None:
        ctx = REGISTRY.get(run_id)
        if not ctx:
            return
        ctx.emit("approval_decision", f"Tool request {'approved' if approved else 'rejected'}",
                 None, {"approval_id": approval_id, "approved": approved, "reason": reason})
        db.update("runs", run_id, {"status": "queued"})
        self.q.put((run_id, {"resume": {"approved": approved, "reason": reason}}))

    def _expire(self, approval_id: str) -> None:
        with self.lock:
            ap = db.query_one("SELECT * FROM approvals WHERE id=?", (approval_id,))
            if not ap or ap["status"] != "pending":
                return
            db.update("approvals", approval_id, {"status": "expired", "decided_at": time.time()})
            self.timers.pop(approval_id, None)
        self._resume(ap["run_id"], False, "approval timed out", approval_id)

    def _cancel_approvals(self, run_id: str) -> None:
        with self.lock:
            for ap in db.query("SELECT id FROM approvals WHERE run_id=? AND status='pending'", (run_id,)):
                db.update("approvals", ap["id"], {"status": "cancelled", "decided_at": time.time()})
                t = self.timers.pop(ap["id"], None)
                if t:
                    t.cancel()

    def _finish(self, run_id: str, status: str, error: str | None = None) -> None:
        with self.lock:
            run = self.get_run(run_id)
            if not run or run["status"] in TERMINAL:
                return
            db.update("runs", run_id, {"status": status, "error": error, "finished_at": time.time()})
        ctx = REGISTRY.pop(run_id, None)
        if ctx:
            ctx.emit(f"run_{status}", error or status.capitalize(), None)
        self._drop_checkpoint(run_id)
        if status == "completed" and ctx and ctx.options.get("use_memory"):
            threading.Thread(target=self._store_memory, args=(run_id,), daemon=True).start()

    def _store_memory(self, run_id: str) -> None:
        try:
            run = self.get_run(run_id)
            saved = memory.remember_run(run)
            _event(run_id, "memory_saved", f"Stored {len(saved)} long-term memories",
                   {"ids": [m["id"] for m in saved], "qdrant": all(m["indexed"] for m in saved)})
        except Exception as e:
            log.warning("memory store failed for %s: %s", run_id, e)
            _event(run_id, "memory_error", f"Could not store memory: {e}")

    def _initial_state(self, ctx: RunContext, task: str) -> dict:
        memories: list[dict] = []
        if ctx.options.get("use_memory"):
            try:
                owner = (db.query_one("SELECT user_id FROM runs WHERE id=?", (ctx.run_id,)) or {}).get("user_id")
                memories, backend = memory.recall(task, exclude_run=ctx.run_id, user_id=owner)
                ctx.emit("memory_recall", f"Recalled {len(memories)} relevant memories via {backend}", None,
                         {"backend": backend, "items": [{"id": m["id"], "kind": m["kind"],
                                                         "similarity": m["similarity"]} for m in memories]})
            except Exception as e:
                ctx.emit("memory_error", f"Memory recall unavailable: {e}")
        return {"run_id": ctx.run_id, "task": task,
                "memories": [{k: m[k] for k in ("id", "kind", "content", "similarity")} for m in memories]}

    def _execute(self, run_id: str, job: dict | None) -> None:
        ctx = REGISTRY.get(run_id)
        run = self.get_run(run_id)
        if ctx is None or run is None or run["status"] in TERMINAL:
            return
        if ctx.cancel.is_set():
            self._finish(run_id, "cancelled", "Cancelled by user")
            return
        ram = free_ram_mb()
        if ram is not None and ram < config.MIN_FREE_RAM_MB:
            self._finish(run_id, "failed", f"Not enough free RAM to run a local model ({ram} MB free, "
                                           f"{config.MIN_FREE_RAM_MB} MB required)")
            return
        if job is not None and ctx.deadline_at is not None:
            now = time.time()
            pause = (now - ctx.paused_at) if (ctx.paused_at and "resume" in job) else 0.0
            if now > ctx.deadline_at + pause:  # persisted deadline: a restart does not reset the clock
                self._finish(run_id, "failed", "Execution limit reached: the run's deadline passed "
                                               "(backend downtime counts; approval waits do not)")
                return
        cfg = {"configurable": {"thread_id": run_id}, "recursion_limit": config.RECURSION_LIMIT}
        graph = build_graph(ctx, CHECKPOINTER)
        inp: Any
        if job is None:
            inp = None  # set below after status update
        elif "resume" in job:
            inp = Command(resume=job["resume"])
            ctx.resume_clock()
        else:  # recovery after restart
            snap = graph.get_state(cfg)
            if not snap.values:
                job = None
            elif any(t.interrupts for t in snap.tasks):
                self._request_approval(ctx, next(t.interrupts[0].value for t in snap.tasks if t.interrupts))
                return
            elif not snap.next:
                db.update("runs", run_id, {"final_output": snap.values.get("final_output", "")})
                self._finish(run_id, "completed")
                return
            inp = None  # continue from the checkpoint
        fields: dict[str, Any] = {"status": "running"}
        if job is None:
            fields["started_at"] = time.time()
            ctx.start_clock()
            ctx.emit("run_started", f"Running with {ctx.model}", None,
                     {"free_ram_mb": ram, "parallel_limit": ctx.parallel_limit()[0]})
            inp = self._initial_state(ctx, run["task"])
        db.update("runs", run_id, fields)
        try:
            pending = None
            for chunk in graph.stream(inp, cfg, stream_mode="updates"):
                if "__interrupt__" in chunk:
                    pending = chunk["__interrupt__"][0].value
            if pending is not None:
                self._request_approval(ctx, pending)
                return
            final = graph.get_state(cfg).values
            db.update("runs", run_id, {"final_output": final.get("final_output", "")})
            self._finish(run_id, "completed")
        except Cancelled:
            self._finish(run_id, "cancelled", "Cancelled by user")
        except LimitExceeded as e:
            self._finish(run_id, "failed", f"Execution limit reached: {e}")
        except Exception as e:
            log.exception("run %s failed", run_id)
            ctx.emit("error", f"{type(e).__name__}: {e}", None)
            self._finish(run_id, "failed", f"{type(e).__name__}: {e}")
        finally:
            ctx.live_reset(None)

    def _request_approval(self, ctx: RunContext, action: dict) -> None:
        ctx.pause_clock()
        # never create a second approval request for the same pending action (e.g. after recovery)
        for ap in db.query("SELECT * FROM approvals WHERE run_id=? AND status='pending'", (ctx.run_id,)):
            p = ap["payload"] or {}
            if p.get("step") == action.get("step") and p.get("tool") == action.get("tool") \
                    and p.get("payload") == action.get("payload"):
                db.update("runs", ctx.run_id, {"status": "awaiting_approval"})
                if ap["id"] not in self.timers:
                    self._arm_timer(ap["id"], max(5.0, ap["created_at"] + config.APPROVAL_TIMEOUT_S - time.time()))
                return
        aid = uuid.uuid4().hex[:12]
        db.insert("approvals", {"id": aid, "run_id": ctx.run_id, "agent": action["agent"],
                                "tool": action["tool"], "payload": action, "status": "pending",
                                "created_at": time.time()})
        db.update("runs", ctx.run_id, {"status": "awaiting_approval"})
        ctx.emit("approval_required", f"{action['label']} — waiting for human approval",
                 action["agent"], {"approval_id": aid, **action})
        self._arm_timer(aid, config.APPROVAL_TIMEOUT_S)
        if ctx.cancel.is_set():
            self._cancel_approvals(ctx.run_id)
            self._finish(ctx.run_id, "cancelled", "Cancelled by user")


MANAGER = RunManager()
