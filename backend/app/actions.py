"""At-most-once ledger for approved tool actions.

A tool action is identified by a hash of (run, step, tool, payload). Before executing, the approval node
claims the key with an atomic INSERT. If the backend restarts and LangGraph replays the approval node:
  - a key marked `executed`/`failed` returns the recorded result (no second execution);
  - a key still `started` means the previous attempt was interrupted mid-execution: it is reported
    "in doubt" and NOT re-run, so a side-effecting action can never happen twice.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time

from . import db


def action_key(run_id: str, action: dict) -> str:
    blob = json.dumps({"run": run_id, "step": action.get("step"), "tool": action.get("tool"),
                       "payload": action.get("payload")}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def claim(key: str, run_id: str, action: dict) -> dict:
    try:
        db.insert("tool_actions", {"key": key, "run_id": run_id, "step": action.get("step"),
                                   "tool": action.get("tool"), "status": "started", "started_at": time.time()})
        return {"state": "claimed"}
    except sqlite3.IntegrityError:
        row = db.query_one("SELECT * FROM tool_actions WHERE key=?", (key,))
        if row and row["status"] in ("executed", "failed"):
            return {"state": "done", "result": row["result"]}
        return {"state": "in_doubt"}


def finish(key: str, status: str, result: dict) -> None:
    db.execute("UPDATE tool_actions SET status=?, result=?, finished_at=? WHERE key=?",
               (status, json.dumps(result, default=str), time.time(), key))
