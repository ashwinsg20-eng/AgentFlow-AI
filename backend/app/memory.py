"""Long-term agent memory.

SQLite (`memories` table) is the source of truth; Qdrant is the vector index for similarity search.
Embeddings come from the locally installed `nomic-embed-text` model in Ollama. If Qdrant is not
reachable, recall falls back to brute-force cosine similarity over the embeddings stored in SQLite.

Qdrant is AgentFlow's own installation (config.QDRANT_BIN, default backend/vendor/qdrant/qdrant.exe,
installed by scripts/install_qdrant.ps1), started with this project's storage folder and port (6343).
"""
from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import threading
import time
import uuid
from pathlib import Path

import httpx

from . import config, db

log = logging.getLogger("agentflow.memory")
_qdrant_proc: subprocess.Popen | None = None
_dim: int | None = None
STATE = {"qdrant": False, "qdrant_started_by_us": False, "embed_model": config.EMBED_MODEL, "error": None,
         "qdrant_bin": config.QDRANT_BIN}


# ------------------------------------------------------------------ qdrant process
def _qdrant_up() -> bool:
    try:
        return httpx.get(f"{config.QDRANT_URL}/collections", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


def start_qdrant() -> bool:
    """Start our Qdrant instance if it is not already running (no download, own storage)."""
    global _qdrant_proc
    if _qdrant_up():
        STATE["qdrant"] = True
        return True
    exe = Path(config.QDRANT_BIN)
    if not (config.QDRANT_AUTOSTART and exe.exists()):
        STATE.update(qdrant=False, error=f"Qdrant not running and binary not found at {exe} "
                                         "(run scripts/install_qdrant.ps1 or set AGENTFLOW_QDRANT_BIN)")
        return False
    port = int(config.QDRANT_URL.rsplit(":", 1)[-1])
    runtime = config.QDRANT_STORAGE.parent / "qdrant_runtime"
    runtime.mkdir(parents=True, exist_ok=True)
    config.QDRANT_STORAGE.mkdir(parents=True, exist_ok=True)
    env = {**os.environ,
           "QDRANT__SERVICE__HOST": "127.0.0.1",
           "QDRANT__SERVICE__HTTP_PORT": str(port),
           "QDRANT__SERVICE__GRPC_PORT": str(port + 1),
           "QDRANT__STORAGE__STORAGE_PATH": str(config.QDRANT_STORAGE),
           "QDRANT__STORAGE__SNAPSHOTS_PATH": str(config.QDRANT_STORAGE.parent / "qdrant_snapshots"),
           "QDRANT__LOG_LEVEL": "WARN"}
    log_f = open(runtime / "qdrant.log", "ab")
    _qdrant_proc = subprocess.Popen([str(exe), "--disable-telemetry"], cwd=str(runtime), env=env,
                                    stdout=log_f, stderr=subprocess.STDOUT,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for _ in range(40):
        if _qdrant_up():
            STATE.update(qdrant=True, qdrant_started_by_us=True, error=None)
            log.info("Qdrant started on %s (pid %s)", config.QDRANT_URL, _qdrant_proc.pid)
            return True
        if _qdrant_proc.poll() is not None:
            break
        time.sleep(0.25)
    STATE.update(qdrant=False, error="Qdrant failed to start; see data/qdrant_runtime/qdrant.log")
    return False


def stop_qdrant() -> None:
    global _qdrant_proc
    if _qdrant_proc and _qdrant_proc.poll() is None:
        _qdrant_proc.terminate()
        try:
            _qdrant_proc.wait(5)
        except subprocess.TimeoutExpired:
            _qdrant_proc.kill()
    _qdrant_proc = None


def _ensure_collection(dim: int) -> None:
    r = httpx.get(f"{config.QDRANT_URL}/collections/{config.QDRANT_COLLECTION}", timeout=5)
    if r.status_code == 200:
        return
    httpx.put(f"{config.QDRANT_URL}/collections/{config.QDRANT_COLLECTION}", timeout=10,
              json={"vectors": {"size": dim, "distance": "Cosine"}}).raise_for_status()


# ------------------------------------------------------------------ embeddings
def embed(text: str, kind: str = "document") -> list[float]:
    prefix = "search_query: " if kind == "query" else "search_document: "
    r = httpx.post(f"{config.OLLAMA_URL}/api/embed", timeout=60,
                   json={"model": config.EMBED_MODEL, "input": prefix + text[:2000], "keep_alive": "2m"})
    r.raise_for_status()
    return r.json()["embeddings"][0]


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


# ------------------------------------------------------------------ API
def remember(*, kind: str, task: str, content: str, run_id: str | None = None, agent: str | None = None,
             score: float | None = None, embed_text: str | None = None, user_id: str | None = None) -> dict:
    mid = str(uuid.uuid4())
    vec = embed(embed_text or task)
    row = {"id": mid, "kind": kind, "agent": agent, "task": task[:2000], "content": content[:4000],
           "score": score, "run_id": run_id, "created_at": time.time(), "embedding": json.dumps(vec),
           "indexed": 0, "user_id": user_id}
    db.insert("memories", row)
    if STATE["qdrant"] or _qdrant_up():
        try:
            _ensure_collection(len(vec))
            httpx.put(f"{config.QDRANT_URL}/collections/{config.QDRANT_COLLECTION}/points?wait=true", timeout=10,
                      json={"points": [{"id": mid, "vector": vec,
                                        "payload": {"kind": kind, "agent": agent, "run_id": run_id,
                                                    "user_id": user_id or ""}}]}
                      ).raise_for_status()
            db.update("memories", mid, {"indexed": 1})
        except httpx.HTTPError as e:
            log.warning("Qdrant upsert failed, memory kept in SQLite only: %s", e)
    return get(mid)


def get(mid: str) -> dict | None:
    return db.query_one("SELECT id, kind, agent, task, content, score, run_id, created_at, indexed, user_id "
                        "FROM memories WHERE id=?", (mid,))


def recall(query: str, top_k: int = config.MEMORY_TOP_K, min_score: float = config.MEMORY_MIN_SCORE,
           exclude_run: str | None = None, user_id: str | None = None) -> tuple[list[dict], str]:
    """Return (memories, backend) most similar to `query`, restricted to one owner's memories.
    The owner filter is applied in Qdrant and re-checked against SQLite (the source of truth)."""
    vec = embed(query, "query")
    hits: list[tuple[str, float]] = []
    backend = "qdrant"
    try:
        if not (STATE["qdrant"] or _qdrant_up()):
            raise httpx.ConnectError("qdrant down")
        r = httpx.post(f"{config.QDRANT_URL}/collections/{config.QDRANT_COLLECTION}/points/search", timeout=10,
                       json={"vector": vec, "limit": top_k + 2, "score_threshold": min_score,
                             "filter": {"must": [{"key": "user_id", "match": {"value": user_id or ""}}]}})
        if r.status_code == 404:  # no collection yet => no memories
            return [], backend
        r.raise_for_status()
        hits = [(h["id"], h["score"]) for h in r.json()["result"]]
    except httpx.HTTPError:
        backend = "sqlite"
        rows = db.query("SELECT id, embedding FROM memories WHERE coalesce(user_id,'')=?", (user_id or "",))
        scored = [(r["id"], _cos(vec, json.loads(r["embedding"]))) for r in rows]
        hits = sorted([h for h in scored if h[1] >= min_score], key=lambda h: -h[1])[: top_k + 2]
    out = []
    for mid, score in hits:
        m = get(mid)
        if m and (m.get("user_id") or "") == (user_id or "") and (exclude_run is None or m["run_id"] != exclude_run):
            m["similarity"] = round(score, 3)
            out.append(m)
    return out[:top_k], backend


def delete(mid: str) -> None:
    db.execute("DELETE FROM memories WHERE id=?", (mid,))
    if _qdrant_up():
        httpx.post(f"{config.QDRANT_URL}/collections/{config.QDRANT_COLLECTION}/points/delete?wait=true",
                   timeout=10, json={"points": [mid]})


def reindex_missing() -> int:
    """Index memories that were stored while Qdrant was down."""
    if not _qdrant_up():
        return 0
    rows = db.query("SELECT id, kind, agent, run_id, embedding, user_id FROM memories WHERE indexed=0")
    if not rows:
        return 0
    _ensure_collection(len(json.loads(rows[0]["embedding"])))
    pts = [{"id": r["id"], "vector": json.loads(r["embedding"]),
            "payload": {"kind": r["kind"], "agent": r["agent"], "run_id": r["run_id"],
                        "user_id": r["user_id"] or ""}} for r in rows]
    httpx.put(f"{config.QDRANT_URL}/collections/{config.QDRANT_COLLECTION}/points?wait=true", timeout=30,
              json={"points": pts}).raise_for_status()
    for r in rows:
        db.update("memories", r["id"], {"indexed": 1})
    return len(rows)


def remember_run(run: dict) -> list[dict]:
    """Distil a finished run into memories: an outcome summary, plus a lesson if review found issues."""
    review = run.get("review") or {}
    agents = " -> ".join(s["agent"] for s in run.get("plan", []))
    approved = review.get("approved")
    outcome = "approved" if approved else ("not approved" if review else "no review")
    score_txt = f" (score {review['score']}/10)" if review.get("score") else ""
    summary = (f"Plan used: {agents}. Outcome: {outcome}{score_txt}.\n"
               f"Result excerpt: {(run.get('final_output') or '')[:700]}")
    uid = run.get("user_id")
    saved = [remember(kind="run_summary", task=run["task"], content=summary, run_id=run["id"],
                      score=review.get("score"), user_id=uid)]
    failed = [c for c in review.get("checks", []) if not c.get("passed") and not c.get("advisory")]
    unmet = [c["criterion"] for c in review.get("criteria", []) if not c.get("verified")]
    if review and (not approved or failed or unmet):
        lesson = "Issues found by the reviewer on a similar task: " + "; ".join(
            [review.get("feedback", "")] + [c["name"] + ": " + c["detail"] for c in failed] +
            [f"unverified criterion: {u}" for u in unmet])
        saved.append(remember(kind="lesson", task=run["task"], content=lesson[:1500], run_id=run["id"],
                              score=review.get("score"), user_id=uid))
    return saved


def init_async() -> None:
    def _go():
        try:
            if start_qdrant():
                n = reindex_missing()
                if n:
                    log.info("indexed %d memories into Qdrant", n)
        except Exception as e:  # memory is optional; never block startup
            STATE["error"] = str(e)
            log.warning("memory init failed: %s", e)
    threading.Thread(target=_go, daemon=True, name="memory-init").start()
