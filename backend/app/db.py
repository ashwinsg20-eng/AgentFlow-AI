"""SQLite persistence (stdlib sqlite3, one shared connection guarded by a lock)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,              -- supervisor | worker | reviewer
    description TEXT NOT NULL DEFAULT '',
    system_prompt TEXT NOT NULL,
    model TEXT,                      -- NULL = run default model
    temperature REAL NOT NULL DEFAULT 0.3,
    enabled INTEGER NOT NULL DEFAULT 1,
    tool TEXT,                       -- run_python | wikipedia | NULL
    builtin INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    task TEXT NOT NULL,
    status TEXT NOT NULL,
    model TEXT NOT NULL,
    options TEXT NOT NULL DEFAULT '{}',
    plan TEXT NOT NULL DEFAULT '[]',
    results TEXT NOT NULL DEFAULT '[]',
    review TEXT,
    final_output TEXT,
    error TEXT,
    llm_calls INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    ts REAL NOT NULL,
    type TEXT NOT NULL,
    agent TEXT,
    message TEXT NOT NULL DEFAULT '',
    data TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, id);
CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    agent TEXT NOT NULL,
    tool TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,            -- pending | approved | rejected | expired | cancelled
    created_at REAL NOT NULL,
    decided_at REAL
);
CREATE TABLE IF NOT EXISTS memories (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,              -- run_summary | lesson | note
    agent TEXT,
    task TEXT NOT NULL,
    content TEXT NOT NULL,
    score REAL,
    run_id TEXT,
    created_at REAL NOT NULL,
    embedding TEXT NOT NULL,         -- JSON float array (fallback search + Qdrant re-index)
    indexed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    agent TEXT,
    step INTEGER,
    model TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    ok INTEGER NOT NULL,
    error TEXT,
    started_at REAL NOT NULL,
    latency_ms INTEGER,
    ttft_ms INTEGER,
    prompt_tokens INTEGER,
    completion_tokens INTEGER
);
CREATE INDEX IF NOT EXISTS idx_llm_calls_run ON llm_calls(run_id);
CREATE TABLE IF NOT EXISTS tool_actions (
    key TEXT PRIMARY KEY,            -- hash(run, step, tool, payload): at-most-once execution
    run_id TEXT NOT NULL,
    step INTEGER,
    tool TEXT NOT NULL,
    status TEXT NOT NULL,            -- started | executed | failed
    result TEXT,
    started_at REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS benchmarks (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,            -- running | completed | failed | interrupted
    model TEXT NOT NULL,
    config TEXT NOT NULL DEFAULT '{}',
    summary TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    finished_at REAL
);
CREATE TABLE IF NOT EXISTS benchmark_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    benchmark_id TEXT NOT NULL,
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    task TEXT NOT NULL,
    run_id TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    passed INTEGER,
    score REAL,
    checks TEXT NOT NULL DEFAULT '[]',
    latency_s REAL,
    llm_calls INTEGER,
    error TEXT
);
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,     -- scrypt$N$r$p$salt$hash
    role TEXT NOT NULL,              -- admin | user
    created_at REAL NOT NULL,
    failed_logins INTEGER NOT NULL DEFAULT 0,
    locked_until REAL NOT NULL DEFAULT 0,
    disabled INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,             -- sha256(token); the token itself is never stored
    user_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    last_seen REAL NOT NULL,
    expires_at REAL NOT NULL,
    ip TEXT,
    user_agent TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
"""

JSON_COLS = {"options", "plan", "results", "review", "payload", "data", "config", "summary", "checks", "result"}

DEFAULT_AGENTS = [
    dict(
        id="supervisor", name="Supervisor", kind="supervisor", position=0, tool=None,
        description="Plans the task and delegates ordered steps to specialist agents.",
        system_prompt=(
            "You are the supervisor of a team of AI agents. Break the user's task into a short, "
            "ordered plan. Each step is assigned to exactly one agent. Use only the agents that "
            "are needed, never more steps than allowed, and put the agent that writes the final "
            "deliverable last."
        ),
    ),
    dict(
        id="research", name="Research", kind="worker", position=1, tool="web_search",
        description="Gathers facts with cited, verified web sources (web search needs approval; Wikipedia selectable).",
        system_prompt=(
            "You are a research specialist. Gather the key facts, definitions and context needed "
            "for the task. Be factual and say clearly when you are unsure."
        ),
    ),
    dict(
        id="coding", name="Coding", kind="worker", position=2, tool="run_python",
        description="Writes code. Can request sandboxed Python execution (needs approval).",
        system_prompt=(
            "You are a senior software engineer. Write correct, minimal, well-commented code "
            "that solves the assignment, and explain it briefly."
        ),
    ),
    dict(
        id="analysis", name="Analysis", kind="worker", position=3, tool="calculator",
        description="Analyses information, compares options, does calculations with an exact calculator, draws conclusions.",
        system_prompt=(
            "You are an analyst. Examine the available information critically, compare options, "
            "identify trade-offs and risks, and state clear conclusions."
        ),
    ),
    dict(
        id="writing", name="Writing", kind="worker", position=4, tool=None,
        description="Produces the final, well-structured deliverable.",
        system_prompt=(
            "You are a professional writer. Turn the team's work into a clear, well-structured "
            "final answer in Markdown that directly addresses the user's task."
        ),
    ),
    dict(
        id="reviewer", name="Reviewer", kind="reviewer", position=5, tool=None,
        description="Checks the final deliverable for correctness and completeness.",
        system_prompt=(
            "You are a strict quality reviewer. Judge whether the deliverable fully and correctly "
            "answers the task. Approve only if it is complete and accurate."
        ),
    ),
]


def connect() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
            _conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA journal_mode=WAL")
            _conn.execute("PRAGMA foreign_keys=ON")
            _conn.executescript(SCHEMA)
            _migrate(_conn)
            _seed_agents(_conn)
            _conn.commit()
        return _conn


def close() -> None:
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


# Additive column migrations for databases created by earlier versions (existing data is kept).
MIGRATIONS = {
    "runs": {"deadline_at": "REAL", "paused_at": "REAL", "user_id": "TEXT"},
    "memories": {"user_id": "TEXT"},
    "benchmarks": {"user_id": "TEXT"},
    "approvals": {"decided_by": "TEXT"},
    "benchmark_items": {"reviewer_approved": "INTEGER", "model": "TEXT"},
}


def _migrate(conn: sqlite3.Connection) -> None:
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col, typ in cols.items():
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    # one-time: the built-in analysis agent gains the deterministic calculator if it has no tool set
    if not conn.execute("SELECT 1 FROM meta WHERE key='migration_calculator'").fetchone():
        conn.execute("UPDATE agents SET tool='calculator' WHERE id='analysis' AND builtin=1 AND tool IS NULL")
        conn.execute("INSERT INTO meta (key, value) VALUES ('migration_calculator', ?)", (str(time.time()),))
    # one-time: the built-in research agent switches from Wikipedia to cited web search (Wikipedia stays selectable)
    if not conn.execute("SELECT 1 FROM meta WHERE key='migration_web_search'").fetchone():
        conn.execute("UPDATE agents SET tool='web_search', description=? WHERE id='research' AND builtin=1 "
                     "AND tool='wikipedia'", (DEFAULT_AGENTS[1]["description"],))
        conn.execute("INSERT INTO meta (key, value) VALUES ('migration_web_search', ?)", (str(time.time()),))
    conn.execute("CREATE INDEX IF NOT EXISTS idx_runs_user ON runs(user_id, created_at)")


def _seed_agents(conn: sqlite3.Connection) -> None:
    now = time.time()
    for a in DEFAULT_AGENTS:
        conn.execute(
            "INSERT OR IGNORE INTO agents (id,name,kind,description,system_prompt,model,temperature,"
            "enabled,tool,builtin,position,updated_at) VALUES (?,?,?,?,?,NULL,?,1,?,1,?,?)",
            (a["id"], a["name"], a["kind"], a["description"], a["system_prompt"],
             0.2 if a["kind"] != "worker" else 0.4, a["tool"], a["position"], now),
        )


def _row(r: sqlite3.Row | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    for k in JSON_COLS & d.keys():
        if isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except json.JSONDecodeError:
                pass
    if "enabled" in d:
        d["enabled"] = bool(d["enabled"])
    if "builtin" in d:
        d["builtin"] = bool(d["builtin"])
    return d


def query(sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    with _lock:
        return [_row(r) for r in connect().execute(sql, params).fetchall()]


def query_one(sql: str, params: tuple = ()) -> dict[str, Any] | None:
    with _lock:
        return _row(connect().execute(sql, params).fetchone())


def execute(sql: str, params: tuple = ()) -> int:
    with _lock:
        c = connect()
        cur = c.execute(sql, params)
        c.commit()
        return cur.lastrowid


def _enc(v: Any) -> Any:
    return json.dumps(v) if isinstance(v, (dict, list)) else v


def update(table: str, key: str, fields: dict[str, Any]) -> None:
    if not fields:
        return
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE {table} SET {cols} WHERE id=?", tuple(_enc(v) for v in fields.values()) + (key,))


def insert(table: str, fields: dict[str, Any]) -> int:
    cols = ", ".join(fields)
    marks = ", ".join("?" for _ in fields)
    return execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(_enc(v) for v in fields.values()))
