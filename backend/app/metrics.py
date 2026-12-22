"""Evaluation metrics computed from recorded runs and LLM calls (nothing estimated)."""
from __future__ import annotations

import time

from . import db


def _pct(values: list[float], p: float) -> float | None:
    if not values:
        return None
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(v) - 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 2)


def summary(days: float = 30, origin: str | None = None, user_id: str | None = None) -> dict:
    since = time.time() - days * 86400
    runs = db.query("SELECT id, status, review, llm_calls, started_at, finished_at, created_at, model, options, results "
                    "FROM runs WHERE created_at >= ? AND coalesce(user_id,'')=? ORDER BY created_at", (since, user_id or ""))
    if origin == "user":
        runs = [r for r in runs if not str((r.get("options") or {}).get("origin", "user")).startswith("benchmark")]
    elif origin == "benchmark":
        runs = [r for r in runs if str((r.get("options") or {}).get("origin", "")).startswith("benchmark")]
    ids = {r["id"] for r in runs}
    finished = [r for r in runs if r["status"] in ("completed", "failed", "cancelled", "interrupted")]
    completed = [r for r in finished if r["status"] == "completed"]
    reviewed = [r for r in completed if r.get("review")]
    approved = [r for r in reviewed if r["review"].get("approved")]
    durations = [r["finished_at"] - r["started_at"] for r in completed if r["started_at"] and r["finished_at"]]

    calls = [c for c in db.query("SELECT * FROM llm_calls WHERE started_at >= ?", (since,)) if c["run_id"] in ids]
    agents: dict[str, dict] = {}
    for c in calls:
        a = agents.setdefault(c["agent"] or "?", {"calls": 0, "failed_calls": 0, "retries": 0, "latency": [],
                                                  "ttft": [], "completion_tokens": 0, "prompt_tokens": 0,
                                                  "steps": 0, "step_seconds": []})
        a["calls"] += 1
        a["failed_calls"] += 0 if c["ok"] else 1
        a["retries"] += 1 if c["attempt"] > 0 else 0
        if c["latency_ms"] is not None:
            a["latency"].append(c["latency_ms"])
        if c["ttft_ms"] is not None:
            a["ttft"].append(c["ttft_ms"])
        a["completion_tokens"] += c["completion_tokens"] or 0
        a["prompt_tokens"] += c["prompt_tokens"] or 0
    for r in runs:
        for res in r.get("results") or []:
            a = agents.get(res.get("agent"))
            if a is not None and res.get("finished_at") and res.get("started_at"):
                a["steps"] += 1
                a["step_seconds"].append(res["finished_at"] - res["started_at"])
    agent_rows = []
    for name, a in agents.items():
        gen_s = sum(a["latency"]) / 1000
        agent_rows.append({
            "agent": name, "calls": a["calls"], "failed_calls": a["failed_calls"], "retries": a["retries"],
            "retry_rate": round(a["retries"] / a["calls"], 3) if a["calls"] else 0,
            "p50_latency_ms": _pct(a["latency"], 0.5), "p90_latency_ms": _pct(a["latency"], 0.9),
            "p50_ttft_ms": _pct(a["ttft"], 0.5), "completion_tokens": a["completion_tokens"],
            "prompt_tokens": a["prompt_tokens"],
            "tokens_per_s": round(a["completion_tokens"] / gen_s, 1) if gen_s else None,
            "steps": a["steps"], "avg_step_s": round(sum(a["step_seconds"]) / len(a["step_seconds"]), 1) if a["step_seconds"] else None,
        })
    models: dict[str, dict] = {}
    for c in calls:
        m = models.setdefault(c["model"], {"model": c["model"], "calls": 0, "prompt_tokens": 0,
                                           "completion_tokens": 0, "latency": []})
        m["calls"] += 1
        m["prompt_tokens"] += c["prompt_tokens"] or 0
        m["completion_tokens"] += c["completion_tokens"] or 0
        if c["latency_ms"] is not None:
            m["latency"].append(c["latency_ms"])
    model_rows = [{**{k: v for k, v in m.items() if k != "latency"}, "p50_latency_ms": _pct(m["latency"], 0.5),
                   "share": round(m["calls"] / len(calls), 3) if calls else 0} for m in models.values()]
    lat = [c["latency_ms"] for c in calls if c["latency_ms"] is not None]
    retries = sum(1 for c in calls if c["attempt"] > 0)
    bench = None
    latest = db.query("SELECT * FROM benchmarks WHERE status='completed' AND coalesce(user_id,'')=? "
                      "ORDER BY created_at DESC", (user_id or "",))
    if latest:
        by_model: dict[str, dict] = {}
        for b in latest:
            suite = (b.get("config") or {}).get("suite", "core")
            by_model.setdefault(f"{b['model']}|{suite}", {"id": b["id"], "model": b["model"], "suite": suite,
                                             "created_at": b["created_at"],
                                             **{k: b["summary"].get(k) for k in (
                                                 "tasks", "passed", "pass_rate", "avg_score", "avg_latency_s",
                                                 "total_llm_calls", "reviewer_agreement", "reviewer_approval_rate")}})
        first = latest[0]
        bench = {"latest": by_model[f"{first['model']}|{(first.get('config') or {}).get('suite', 'core')}"],
                 "by_model": list(by_model.values())}
    return {
        "window_days": days,
        "benchmark": bench,
        "runs": {"total": len(runs), "finished": len(finished), "completed": len(completed),
                 "failed": sum(r["status"] == "failed" for r in finished),
                 "cancelled": sum(r["status"] == "cancelled" for r in finished),
                 "reviewed": len(reviewed), "approved": len(approved),
                 "completion_rate": round(len(completed) / len(finished), 3) if finished else None,
                 "approval_rate": round(len(approved) / len(reviewed), 3) if reviewed else None},
        "latency": {"run_p50_s": _pct(durations, 0.5), "run_p90_s": _pct(durations, 0.9),
                    "llm_p50_ms": _pct(lat, 0.5), "llm_p90_ms": _pct(lat, 0.9)},
        "retries": {"total": retries, "rate": round(retries / len(calls), 3) if calls else 0,
                    "failed_calls": sum(1 for c in calls if not c["ok"])},
        "llm_calls": len(calls),
        "agents": sorted(agent_rows, key=lambda r: -r["calls"]),
        "models": model_rows,
        "recent": [{"id": r["id"], "status": r["status"], "created_at": r["created_at"],
                    "duration_s": round(r["finished_at"] - r["started_at"], 1) if r["started_at"] and r["finished_at"] else None,
                    "approved": (r.get("review") or {}).get("approved"), "llm_calls": r["llm_calls"]}
                   for r in runs[-40:]],
    }
