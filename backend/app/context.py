"""Per-run context: events, live token streams, cancellation, limits and thread-safe step persistence."""
from __future__ import annotations

import threading
import time
from typing import Any

from . import config, db
from .llm import Cancelled


class LimitExceeded(RuntimeError):
    pass


from .sysinfo import free_ram_mb


class RunContext:
    def __init__(self, run_id: str, model: str, agents: dict[str, dict], options: dict,
                 plan: list[dict] | None = None, results: list[dict] | None = None, llm_calls: int = 0,
                 deadline_at: float | None = None, paused_at: float | None = None):
        self.run_id = run_id
        self.model = model
        self.agents = agents          # snapshot of agent configs taken at run creation
        self.options = options
        self.cancel = threading.Event()
        # Wall-clock deadline persisted in the runs table, so a restart cannot reset it.
        self.deadline_at = deadline_at
        self.paused_at = paused_at
        self.llm_calls = llm_calls
        self.lock = threading.RLock()
        self.plan: list[dict] = plan or []
        self.results: dict[int, dict] = {r["step"]: r for r in (results or [])}
        self.live: dict[str, str] = {}   # stream key ("agent#step") -> recent text
        self.live_version = 0

    # ---- events -------------------------------------------------------
    def emit(self, type_: str, message: str = "", agent: str | None = None, data: Any = None) -> None:
        db.insert("events", {
            "run_id": self.run_id, "ts": time.time(), "type": type_, "agent": agent,
            "message": message, "data": data if data is not None else {},
        })

    def live_reset(self, key: str | None) -> None:
        with self.lock:
            if key is None:
                self.live.clear()
            else:
                self.live[key] = ""
            self.live_version += 1

    def live_end(self, key: str) -> None:
        with self.lock:
            self.live.pop(key, None)
            self.live_version += 1

    def live_append(self, key: str, piece: str) -> None:
        with self.lock:
            self.live[key] = (self.live.get(key, "") + piece)[-4000:]
            self.live_version += 1

    def live_snapshot(self) -> tuple[int, dict[str, str]]:
        with self.lock:
            return self.live_version, dict(self.live)

    # ---- step persistence (parallel-safe) -----------------------------
    def set_plan(self, plan: list[dict]) -> None:
        with self.lock:
            self.plan = [dict(s) for s in plan]
            db.update("runs", self.run_id, {"plan": self.plan})

    def set_step(self, index: int, status: str | None = None, result: dict | None = None) -> None:
        with self.lock:
            if status:
                for s in self.plan:
                    if s["index"] == index:
                        s["status"] = status
            if result is not None:
                self.results[index] = result
            db.update("runs", self.run_id, {"plan": self.plan,
                                            "results": [self.results[k] for k in sorted(self.results)]})

    # ---- limits -------------------------------------------------------
    def check(self) -> None:
        if self.cancel.is_set():
            raise Cancelled("cancelled by user")
        if self.deadline_at is not None and time.time() > self.deadline_at:
            raise LimitExceeded(f"run exceeded its {config.MAX_RUN_SECONDS}s execution deadline")

    def count_llm_call(self) -> None:
        self.check()
        with self.lock:
            if self.llm_calls >= config.MAX_LLM_CALLS:
                raise LimitExceeded(f"run exceeded the limit of {config.MAX_LLM_CALLS} LLM calls")
            self.llm_calls += 1
            db.update("runs", self.run_id, {"llm_calls": self.llm_calls})

    def parallel_limit(self) -> tuple[int, int | None]:
        """How many independent steps may run at once, from currently free RAM."""
        cap = max(1, min(config.MAX_PARALLEL_STEPS, int(self.options.get("max_parallel") or config.MAX_PARALLEL_STEPS)))
        ram = free_ram_mb()
        if ram is None:
            return 1, None
        by_ram = (ram - config.RAM_RESERVE_MB) // max(1, config.RAM_PER_PARALLEL_STEP_MB)
        return max(1, min(cap, int(by_ram))), ram

    # ---- deadline (waiting for a human does not consume execution time) ----
    def start_clock(self) -> None:
        self.deadline_at = time.time() + config.MAX_RUN_SECONDS
        self.paused_at = None
        db.update("runs", self.run_id, {"deadline_at": self.deadline_at, "paused_at": None})

    def pause_clock(self) -> None:
        if self.paused_at is None:
            self.paused_at = time.time()
            db.update("runs", self.run_id, {"paused_at": self.paused_at})

    def resume_clock(self) -> None:
        if self.paused_at is not None:
            if self.deadline_at is not None:
                self.deadline_at += time.time() - self.paused_at
            self.paused_at = None
            db.update("runs", self.run_id, {"deadline_at": self.deadline_at, "paused_at": None})

    def agent_model(self, agent_id: str) -> str:
        return self.agents.get(agent_id, {}).get("model") or self.model


REGISTRY: dict[str, RunContext] = {}
