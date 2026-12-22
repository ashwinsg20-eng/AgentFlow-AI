"""Benchmark suite: representative research, coding, analysis and writing tasks with deterministic graders.

Each task runs through the full orchestration (supervisor, workers, reviewer) on the real local model.
Grading never uses an LLM: string/number checks, word limits, and for coding, the extracted function
is executed against unit tests inside the OS-isolated sandbox. Memory is disabled for benchmark runs
so earlier answers cannot leak into later ones, and tools are disabled so no approval is needed.
"""
from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from typing import Callable

from . import db, isolation, tools

log = logging.getLogger("agentflow.benchmark")
Check = tuple[str, Callable[[str, dict], tuple[bool, str]]]


def contains(*words: str) -> Callable[[str, dict], tuple[bool, str]]:
    def f(text: str, _run: dict) -> tuple[bool, str]:
        missing = [w for w in words if w.lower() not in text.lower()]
        return not missing, ("missing: " + ", ".join(missing)) if missing else "found"
    return f


def matches(pattern: str, label: str) -> Callable[[str, dict], tuple[bool, str]]:
    def f(text: str, _run: dict) -> tuple[bool, str]:
        ok = re.search(pattern, text, re.I) is not None
        return ok, label if ok else f"no match for {label}"
    return f


def under_words(n: int) -> Callable[[str, dict], tuple[bool, str]]:
    """'under N words' = strictly fewer than N (same counting as the reviewer's validator)."""
    from .validators import word_count

    def f(text: str, _run: dict) -> tuple[bool, str]:
        count = word_count(text)
        return count < n, f"{count} words (limit <{n})"
    return f


def _body_lines(text: str) -> list[str]:
    return [ln.strip() for ln in text.split("\n") if ln.strip() and not re.match(r"^(#|---|\*\*Sources|\*\*Code)", ln.strip())]


def exact_lines(n: int) -> Callable[[str, dict], tuple[bool, str]]:
    def f(text: str, _run: dict) -> tuple[bool, str]:
        k = len(_body_lines(text))
        return k == n, f"{k} non-empty lines (need exactly {n})"
    return f


def bullets(n: int, max_words: int) -> Callable[[str, dict], tuple[bool, str]]:
    def f(text: str, _run: dict) -> tuple[bool, str]:
        items = [ln for ln in _body_lines(text) if re.match(r"^([-*•]|\d+[.)])\s+", ln)]
        long = [ln for ln in items if len(re.sub(r"^([-*•]|\d+[.)])\s+", "", ln).split()) >= max_words]
        ok = len(items) == n and not long
        return ok, f"{len(items)} bullets (need {n}), {len(long)} with >= {max_words} words"
    return f


def extract_function(run: dict, name: str) -> str | None:
    texts = [run.get("final_output") or ""] + [r.get("code") or "" for r in run.get("results") or []] + \
            [r.get("content") or "" for r in run.get("results") or []]
    for t in texts:
        blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", t, re.S) or [t]
        for b in blocks:
            if re.search(rf"^\s*def {name}\s*\(", b, re.M):
                return b
    return None


def passes_tests(name: str, tests: str) -> Callable[[str, dict], tuple[bool, str]]:
    def f(_text: str, run: dict) -> tuple[bool, str]:
        code = extract_function(run, name)
        if not code:
            return False, f"no `def {name}` found in output"
        # Drop top-level demo code that might read input or loop; keep imports and definitions.
        try:
            import ast
            tree = ast.parse(code)
            kept = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.Import, ast.ImportFrom, ast.ClassDef, ast.Assign))]
            code = ast.unparse(ast.Module(body=kept, type_ignores=[]))
        except SyntaxError as e:
            return False, f"syntax error: {e.msg} (line {e.lineno})"
        prog = code + "\n\n" + tests + "\nprint('ALL_TESTS_PASSED')\n"
        try:
            out = tools.run_python(prog, timeout_s=10)
        except tools.ToolRejected as e:
            return False, f"not executable: {e}"
        ok = out["ok"] and "ALL_TESTS_PASSED" in out["stdout"]
        return ok, "unit tests passed in sandbox" if ok else f"tests failed: {(out['stderr'] or out['stdout'])[-300:]}"
    return f


SUITE: list[dict] = [
    {"category": "research", "name": "capital_of_australia",
     "task": "What is the capital city of Australia, and in what year did the federal parliament first sit there? Answer concisely.",
     "checks": [("names Canberra", contains("Canberra")), ("gives year 1927", contains("1927"))]},
    {"category": "research", "name": "laws_of_motion",
     "task": "Who formulated the three laws of motion, and in which book were they first published? Answer concisely.",
     "checks": [("names Newton", contains("Newton")), ("names Principia", contains("Principia"))]},
    {"category": "coding", "name": "is_palindrome",
     "task": "Write a Python function `is_palindrome(s)` that returns True if the string reads the same forwards "
             "and backwards, ignoring case and any non-alphanumeric characters, otherwise False.",
     "checks": [("unit tests", passes_tests("is_palindrome",
                 "assert is_palindrome('A man, a plan, a canal: Panama')\nassert is_palindrome('racecar')\n"
                 "assert not is_palindrome('hello')\nassert is_palindrome('')\nassert is_palindrome('No lemon, no melon')"))]},
    {"category": "coding", "name": "fizzbuzz",
     "task": "Write a Python function `fizzbuzz(n)` that returns a list of strings for the numbers 1 to n: 'Fizz' for "
             "multiples of 3, 'Buzz' for multiples of 5, 'FizzBuzz' for multiples of both, otherwise the number as a string.",
     "checks": [("unit tests", passes_tests("fizzbuzz",
                 "r = fizzbuzz(15)\nassert len(r) == 15\nassert r[0] == '1' and r[2] == 'Fizz' and r[4] == 'Buzz'\n"
                 "assert r[14] == 'FizzBuzz' and r[13] == '14'\nassert fizzbuzz(0) == []"))]},
    {"category": "analysis", "name": "quarterly_growth",
     "task": "Quarterly revenue was Q1: 120, Q2: 150, Q3: 90, Q4: 180 (thousand USD). Which quarter had the largest "
             "percentage increase over the previous quarter, and what was that percentage?",
     "checks": [("identifies Q4", matches(r"\bQ4\b|fourth quarter", "Q4")), ("states 100%", matches(r"\b100(\.0+)?\s*%|\b100 percent", "100%"))]},
    {"category": "analysis", "name": "annual_plan_savings",
     "task": "A subscription costs $12 per month or $120 per year. How much money is saved per year by paying annually "
             "instead of monthly, and what percentage discount is that relative to paying monthly?",
     "checks": [("saves $24", matches(r"\$?\s?24\b", "$24")), ("~16.7% discount", matches(r"16\.6\d*\s*%|16\.7\s*%|17\s*%", "16.7%"))]},
    {"category": "writing", "name": "product_description",
     "task": "Write a product description for a waterproof Bluetooth speaker in under 80 words. It must mention "
             "'waterproof' and 'battery life'.",
     "checks": [("mentions required phrases", contains("waterproof", "battery life")), ("under 80 words", under_words(80))]},
    {"category": "writing", "name": "apology_email",
     "task": "Write a short formal email to a client apologising for a delayed shipment. Start with a line beginning "
             "'Subject:' and keep the whole email under 150 words.",
     "checks": [("has Subject line", matches(r"^\s*\**Subject:", "Subject:")), ("apologises", matches(r"apolog", "apology")),
                ("under 150 words", under_words(150))]},
]


# Holdout tasks: written after the core suite and the validators/reference formulas were built, and never
# used to tune prompts, checks or formulas. They measure generalisation rather than fit to the core suite.
HOLDOUT: list[dict] = [
    {"category": "research", "name": "pride_and_prejudice",
     "task": "Who wrote the novel 'Pride and Prejudice', and in what year was it first published? Answer concisely.",
     "checks": [("names Austen", contains("Austen")), ("gives year 1813", contains("1813"))]},
    {"category": "research", "name": "gold_symbol",
     "task": "What is the chemical symbol for gold, and what is its atomic number? Answer concisely.",
     "checks": [("symbol Au", matches(r"\bAu\b", "Au")), ("atomic number 79", matches(r"\b79\b", "79"))]},
    {"category": "coding", "name": "count_vowels",
     "task": "Write a Python function `count_vowels(s)` that returns how many vowels (a, e, i, o, u, case-insensitive) "
             "the string contains.",
     "checks": [("unit tests", passes_tests("count_vowels",
                 "assert count_vowels('Hello World') == 3\nassert count_vowels('') == 0\nassert count_vowels('AEIOU') == 5\n"
                 "assert count_vowels('rhythm') == 0\nassert count_vowels('Programming') == 3"))]},
    {"category": "coding", "name": "second_largest",
     "task": "Write a Python function `second_largest(nums)` that returns the second largest distinct number in a list, "
             "or None if there is no such number.",
     "checks": [("unit tests", passes_tests("second_largest",
                 "assert second_largest([3, 1, 4, 1, 5]) == 4\nassert second_largest([7, 7, 7]) is None\n"
                 "assert second_largest([]) is None\nassert second_largest([2, 9]) == 2\nassert second_largest([-1, -5, -3]) == -3"))]},
    {"category": "analysis", "name": "pen_pricing",
     "task": "A shop sells pens at 3 for $4. How much do 18 pens cost?",
     "checks": [("costs $24", matches(r"\$\s?24(\.00)?\b|\b24(\.00)? dollars", "$24"))]},
    {"category": "analysis", "name": "average_speed",
     "task": "A cyclist rides 120 km in 2 hours and then another 120 km in 3 hours. What is the average speed for the "
             "whole trip in km/h?",
     "checks": [("48 km/h", matches(r"\b48(\.0+)?\s*(km/h|kilomet|kph)", "48 km/h"))]},
    {"category": "writing", "name": "autumn_haiku",
     "task": "Write a haiku about autumn rain. Output only the three lines of the poem.",
     "checks": [("exactly 3 lines", exact_lines(3))]},
    {"category": "writing", "name": "exercise_bullets",
     "task": "List exactly three benefits of regular exercise as bullet points, each bullet under 12 words. "
             "Output only the bullets.",
     "checks": [("3 short bullets", bullets(3, 12))]},
]
SUITES = {"core": SUITE, "holdout": HOLDOUT}


def grade(item: dict, run: dict) -> tuple[bool, float, list[dict]]:
    text = run.get("final_output") or ""
    results = []
    for label, fn in item["checks"]:
        try:
            ok, detail = fn(text, run)
        except Exception as e:  # a grader bug must not crash the benchmark
            ok, detail = False, f"grader error: {e}"
        results.append({"check": label, "passed": ok, "detail": detail})
    score = sum(r["passed"] for r in results) / len(results)
    return score == 1.0, round(score, 3), results


_running = threading.Lock()


def start(manager, model: str | None = None, categories: list[str] | None = None,
          max_parallel: int | None = None, user_id: str | None = None, suite: str = "core") -> dict:
    if not _running.acquire(blocking=False):
        raise ValueError("A benchmark is already running")
    if suite not in SUITES:
        _running.release()
        raise ValueError(f"Unknown suite '{suite}'")
    items = [t for t in SUITES[suite] if not categories or t["category"] in categories]
    if not items:
        _running.release()
        raise ValueError("No benchmark tasks selected")
    bid = uuid.uuid4().hex[:10]
    from .config import DEFAULT_MODEL
    db.insert("benchmarks", {"id": bid, "status": "running", "model": model or DEFAULT_MODEL,
                             "config": {"suite": suite, "categories": categories or "all", "max_parallel": max_parallel,
                                        "sandbox": isolation.STATUS.get("available"), "tasks": len(items)},
                             "created_at": time.time(), "user_id": user_id})
    for t in items:
        db.insert("benchmark_items", {"benchmark_id": bid, "category": t["category"], "name": t["name"],
                                      "task": t["task"], "status": "pending"})
    threading.Thread(target=_run, args=(manager, bid, model, max_parallel, user_id), daemon=True, name=f"bench-{bid}").start()
    return get(bid)


def _run(manager, bid: str, model: str | None, max_parallel: int | None, user_id: str | None = None) -> None:
    try:
        rows = db.query("SELECT * FROM benchmark_items WHERE benchmark_id=? ORDER BY id", (bid,))
        by_name = {t["name"]: t for t in SUITE + HOLDOUT}
        for row in rows:
            item = by_name[row["name"]]
            try:
                run = manager.create_run(item["task"], model, enable_tools=False, use_memory=False,
                                         max_parallel=max_parallel, origin=f"benchmark:{bid}", user_id=user_id)
            except Exception as e:
                db.update("benchmark_items", row["id"], {"status": "error", "error": str(e), "passed": 0, "score": 0})
                continue
            db.update("benchmark_items", row["id"], {"status": "running", "run_id": run["id"]})
            while True:
                time.sleep(1.5)
                run = manager.get_run(run["id"])
                if run is None or run["status"] in ("completed", "failed", "cancelled", "interrupted"):
                    break
            if run is None:
                db.update("benchmark_items", row["id"], {"status": "error", "error": "run deleted"})
                continue
            latency = (run["finished_at"] or time.time()) - (run["started_at"] or run["created_at"])
            if run["status"] != "completed":
                db.update("benchmark_items", row["id"], {"status": run["status"], "passed": 0, "score": 0,
                                                         "latency_s": round(latency, 2), "llm_calls": run["llm_calls"],
                                                         "error": run["error"]})
                continue
            passed, score, checks = grade(item, run)
            rev = (run.get("review") or {}).get("approved")
            db.update("benchmark_items", row["id"], {"status": "graded", "passed": int(passed), "score": score,
                                                     "checks": checks, "latency_s": round(latency, 2),
                                                     "llm_calls": run["llm_calls"], "model": run["model"],
                                                     "reviewer_approved": None if rev is None else int(rev)})
        db.update("benchmarks", bid, {"status": "completed", "finished_at": time.time(), "summary": summarise(bid)})
    except Exception as e:
        log.exception("benchmark %s failed", bid)
        db.update("benchmarks", bid, {"status": "failed", "finished_at": time.time(), "summary": {"error": str(e)}})
    finally:
        _running.release()


def summarise(bid: str) -> dict:
    items = db.query("SELECT * FROM benchmark_items WHERE benchmark_id=?", (bid,))
    cats: dict[str, dict] = {}
    for it in items:
        c = cats.setdefault(it["category"], {"tasks": 0, "passed": 0, "score": 0.0, "latency_s": [], "llm_calls": 0})
        c["tasks"] += 1
        c["passed"] += it["passed"] or 0
        c["score"] += it["score"] or 0
        if it["latency_s"] is not None:
            c["latency_s"].append(it["latency_s"])
        c["llm_calls"] += it["llm_calls"] or 0
    out = {}
    for k, c in cats.items():
        lat = c.pop("latency_s")
        out[k] = {**c, "pass_rate": round(c["passed"] / c["tasks"], 3), "avg_score": round(c["score"] / c["tasks"], 3),
                  "avg_latency_s": round(sum(lat) / len(lat), 1) if lat else None}
    total = len(items)
    passed = sum(i["passed"] or 0 for i in items)
    lats = [i["latency_s"] for i in items if i["latency_s"] is not None]
    for i in items:  # items graded before the column existed: read the verdict from the run
        if i["reviewer_approved"] is None and i["run_id"] and i["passed"] is not None:
            r = db.query_one("SELECT review FROM runs WHERE id=?", (i["run_id"],))
            if r and isinstance(r.get("review"), dict):
                i["reviewer_approved"] = int(bool(r["review"].get("approved")))
    judged = [i for i in items if i["reviewer_approved"] is not None and i["passed"] is not None]
    agree = sum(1 for i in judged if bool(i["reviewer_approved"]) == bool(i["passed"]))
    return {"categories": out, "tasks": total, "passed": passed,
            "reviewer_approval_rate": round(sum(i["reviewer_approved"] for i in judged) / len(judged), 3) if judged else None,
            "reviewer_agreement": round(agree / len(judged), 3) if judged else None,
            "reviewer_false_approvals": sum(1 for i in judged if i["reviewer_approved"] and not i["passed"]),
            "reviewer_false_rejections": sum(1 for i in judged if not i["reviewer_approved"] and i["passed"]),
            "pass_rate": round(passed / total, 3) if total else 0,
            "avg_score": round(sum(i["score"] or 0 for i in items) / total, 3) if total else 0,
            "avg_latency_s": round(sum(lats) / len(lats), 1) if lats else None,
            "total_llm_calls": sum(i["llm_calls"] or 0 for i in items)}


def get(bid: str, user_id: str | None = None) -> dict | None:
    b = db.query_one("SELECT * FROM benchmarks WHERE id=?", (bid,))
    if b and user_id is not None and b.get("user_id") != user_id:
        return None
    if b:
        b["items"] = db.query("SELECT * FROM benchmark_items WHERE benchmark_id=? ORDER BY id", (bid,))
        if b["status"] == "running":
            b["summary"] = summarise(bid)
    return b


def mark_interrupted() -> None:
    db.execute("UPDATE benchmarks SET status='interrupted', finished_at=? WHERE status='running'", (time.time(),))
