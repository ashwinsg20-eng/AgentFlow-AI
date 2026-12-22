"""Run benchmark suites from the command line, with the AgentFlow server stopped.

    cd backend
    .\\.venv\\Scripts\\python scripts\\run_benchmark.py --suite core holdout --model qwen2.5:1.5b qwen2.5:3b

Results are written to the app database, so they appear on the Evaluation page. They belong to the
administrator, or to whoever completes first-run setup if no account exists yet. Only models that are
already installed are used: nothing is downloaded.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", nargs="+", default=["core", "holdout"], choices=["core", "holdout"])
    ap.add_argument("--model", nargs="+", default=["qwen2.5:1.5b"])
    args = ap.parse_args()

    from app import config
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", config.PORT)) == 0:
            print(f"The AgentFlow server is running on port {config.PORT}; stop it first "
                  "(two run managers must not share one database).")
            return 2
    from app import benchmark, db, isolation, llm
    from app.runner import MANAGER
    db.connect()
    installed = llm.chat_models()
    missing = [m for m in args.model if m not in installed]
    if missing:
        print(f"Not installed (no downloads are made): {missing}")
        return 2
    isolation.self_test()  # coding graders run in the OS sandbox
    MANAGER.start()
    owner = (db.query_one("SELECT id FROM users WHERE role='admin' ORDER BY created_at") or {}).get("id")
    rows = []
    for model in args.model:
        for suite in args.suite:
            b = benchmark.start(MANAGER, model, None, None, user_id=owner, suite=suite)
            print(f"[{time.strftime('%H:%M:%S')}] benchmark {b['id']}: {suite} suite on {model}", flush=True)
            while (b := benchmark.get(b["id"]))["status"] == "running":
                time.sleep(5)
            s = b["summary"]
            rows.append({"id": b["id"], "model": model, "suite": suite, **{k: s.get(k) for k in (
                "passed", "tasks", "pass_rate", "avg_score", "avg_latency_s", "total_llm_calls",
                "reviewer_agreement", "reviewer_approval_rate")}})
            print(json.dumps(rows[-1]), flush=True)
            for it in b["items"]:
                print(f"    {'PASS' if it['passed'] else 'FAIL'} {it['category']:9} {it['name']:22} "
                      + "; ".join(f"{c['check']}: {c['detail']}" for c in it["checks"] or [])[:160], flush=True)
    print(json.dumps(rows, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
