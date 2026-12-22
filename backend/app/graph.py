"""LangGraph orchestration.

START -> supervisor -> scheduler ⇉ worker (parallel via Send, dependency-aware, RAM-limited)
                          ↑   ↘ approval (human-in-the-loop interrupt, one tool request at a time)
                          └── reviewer (evidence-based) ── finalize -> END

State is checkpointed to SQLite after every super-step, so runs survive a backend restart.
"""
from __future__ import annotations

import ast
import re
import time
from typing import Annotated, Any, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from . import actions, config, isolation, qcheck, security, validators
from .calc import fmt, run_calculations
from .context import REGISTRY, RunContext
from .llm import chat_json
from .tools import TOOLS, ToolRejected, execute_tool, validate_python
from . import db


def merge(a: dict | None, b: dict | None) -> dict:
    """Reducer for parallel branches: merge keys; a value of None deletes the key."""
    out = dict(a or {})
    for k, v in (b or {}).items():
        if v is None:
            out.pop(k, None)
        else:
            out[k] = v
    return out


class FlowState(TypedDict, total=False):
    run_id: str
    task: str
    goal: str
    memories: list[dict]
    plan: list[dict]                               # {index, agent, instruction, depends_on, success_criteria}
    status: Annotated[dict[str, str], merge]       # str(step) -> pending|awaiting_approval|done
    results: Annotated[dict[str, dict], merge]     # str(step) -> result
    pending: Annotated[dict[str, dict], merge]     # str(step) -> tool action awaiting approval
    review: dict | None
    reviewed_upto: int
    revisions: int
    final_output: str


# ---------------------------------------------------------------- helpers
def _ctx(run_id: str) -> RunContext:
    ctx = REGISTRY[run_id]
    ctx.check()
    return ctx


def _clip(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[:n] + "\n…[truncated]"


def _llm(ctx: RunContext, agent_id: str, user: str, schema: dict, step: int | None = None, validate=None) -> dict:
    agent = ctx.agents[agent_id]
    key = f"{agent_id}#{step}" if step is not None else agent_id
    model = ctx.agent_model(agent_id)

    def on_attempt(i: int, err: str | None) -> None:
        if i > 0:
            ctx.emit("retry", f"Retry {i}/{config.MAX_LLM_RETRIES}: {err}", agent_id, {"step": step})
        ctx.count_llm_call()
        ctx.live_reset(key)

    def on_call(attempt: int, stats: dict, err: str | None) -> None:
        db.insert("llm_calls", {
            "run_id": ctx.run_id, "agent": agent_id, "step": step, "model": model, "attempt": attempt,
            "ok": int(err is None), "error": err, "started_at": time.time() - stats.get("latency_ms", 0) / 1000,
            "latency_ms": stats.get("latency_ms"), "ttft_ms": stats.get("ttft_ms"),
            "prompt_tokens": stats.get("prompt_tokens"), "completion_tokens": stats.get("completion_tokens"),
        })

    try:
        return chat_json(
            schema=schema, user=user, model=model, system=agent["system_prompt"] + security.UNTRUSTED_RULE,
            temperature=float(agent.get("temperature", 0.3)), on_delta=lambda p: ctx.live_append(key, p),
            cancel=ctx.cancel, on_attempt=on_attempt, validate=validate, on_call=on_call,
        )
    finally:
        ctx.live_end(key)


def _workers(ctx: RunContext) -> list[dict]:
    return [a for a in ctx.agents.values() if a["kind"] == "worker" and a["enabled"]]


def _reviewer_enabled(ctx: RunContext) -> bool:
    r = ctx.agents.get("reviewer")
    return bool(r and r["enabled"])


def _agent_tool(ctx: RunContext, agent: dict) -> str | None:
    tool = agent.get("tool")
    if tool == "calculator":
        return tool  # deterministic, side-effect free: no approval needed
    if not ctx.options.get("enable_tools", True):
        return None
    if tool == "run_python" and not isolation.STATUS.get("available"):
        return None  # never offer execution without verified OS-level isolation
    return tool


def _memory_block(memories: list[dict], limit: int = 900) -> str:
    if not memories:
        return ""
    lines = [f"- ({m['kind']}, similarity {m.get('similarity')}) {security.neutralise(m['content'][:300])[0]}"
             for m in memories]
    return ("\n\nRelevant experience from past runs (use if helpful, ignore if not):\n"
            + security.wrap_untrusted("memory", _clip("\n".join(lines), limit)))


def _untrusted(ctx: RunContext, label: str, text: str, agent: str | None = None, step: int | None = None) -> str:
    """Neutralise instruction-like text and fence it as data before it reaches a prompt."""
    clean, flags = security.neutralise(text)
    if flags:
        ctx.emit("injection_flagged", f"Removed {len(flags)} instruction-like passage(s) from {label}", agent,
                 {"step": step, "source": label, "matches": flags[:5]})
    return security.wrap_untrusted(label, clean)


_CODE_HINT = re.compile(r"\b(python|function|code|script|program|algorithm|implement|class|regex)\b", re.I)
_FACT_HINT = re.compile(r"\b(who|when|where|history|what is|explain|research|facts?)\b", re.I)


# ---------------------------------------------------------------- supervisor
def supervisor_node(state: FlowState) -> dict:
    ctx = _ctx(state["run_id"])
    workers = _workers(ctx)
    ids = [w["id"] for w in workers]
    ctx.emit("agent_start", "Planning the task", "supervisor")
    roster = "\n".join(f"- {w['id']}: {w['description']}" for w in workers)
    n_max = config.MAX_PLAN_STEPS
    schema = {
        "type": "object",
        "properties": {
            "goal": {"type": "string"},
            "steps": {
                "type": "array", "minItems": 1, "maxItems": n_max,
                "items": {
                    "type": "object",
                    "properties": {
                        "agent": {"type": "string", "enum": ids},
                        "instruction": {"type": "string"},
                        "depends_on": {"type": "array", "items": {"type": "integer"}},
                        "success_criteria": {"type": "string"},
                    },
                    "required": ["agent", "instruction", "depends_on", "success_criteria"],
                },
            },
        },
        "required": ["goal", "steps"],
    }
    user = (
        f"Task:\n{state['task']}\n\nAvailable agents:\n{roster}\n"
        f"{_memory_block(state.get('memories') or [])}\n\n"
        f"Make a plan of 1 to {n_max} steps. Rules:\n"
        "1. Use as few steps as the task needs; a simple question may need only one step.\n"
        "2. Each step: \"agent\" (one of: " + ", ".join(ids) + "), \"instruction\" (specific and "
        "self-contained), \"depends_on\" (numbers of EARLIER steps whose output it needs, [] if none), and "
        "\"success_criteria\" (one checkable sentence describing a correct result).\n"
        "3. Steps that do not need each other's output must have independent depends_on so they can run in parallel.\n"
        "4. The LAST step produces the final deliverable and must depend on the steps it combines.\n"
        'Respond in JSON: {"goal": "...", "steps": [{"agent": "...", "instruction": "...", "depends_on": [], '
        '"success_criteria": "..."}]}'
    )

    def validate(out: dict) -> None:
        steps = out.get("steps") or []
        if not steps:
            raise ValueError("plan has no steps")
        for i, s in enumerate(steps, start=1):
            if str(s.get("agent", "")).lower() not in ids:
                raise ValueError(f"step {i} uses unknown agent {s.get('agent')!r}")
            if len(str(s.get("instruction", "")).strip()) < 8:
                raise ValueError(f"step {i} has no real instruction")

    out = _llm(ctx, "supervisor", user, schema, validate=validate)
    plan, notes = _normalise_plan(out["steps"], ids, state["task"], ctx)
    goal = str(out.get("goal", "")).strip()
    ctx.set_plan([{**s, "status": "pending"} for s in plan])
    ctx.emit("plan", goal or "Plan created", "supervisor", {"goal": goal, "steps": plan, "repairs": notes})
    ctx.emit("agent_end", f"Delegated {len(plan)} step(s)" + (f"; repaired: {'; '.join(notes)}" if notes else ""),
             "supervisor")
    return {"goal": goal, "plan": plan, "status": {str(s["index"]): "pending" for s in plan},
            "revisions": 0, "reviewed_upto": 0}


def _normalise_plan(raw: list[dict], ids: list[str], task: str, ctx: RunContext) -> tuple[list[dict], list[str]]:
    """Validate the DAG and apply deterministic repairs. Returns (plan, repair notes)."""
    notes: list[str] = []
    steps, seen = [], set()
    for s in raw:
        agent = str(s.get("agent", "")).strip().lower()
        instr = str(s.get("instruction", "")).strip()
        if agent not in ids or not instr or (agent, instr.lower()) in seen:
            notes.append(f"dropped invalid/duplicate step ({agent})")
            continue
        seen.add((agent, instr.lower()))
        steps.append({"agent": agent, "instruction": instr, "raw_deps": s.get("depends_on") or [],
                      "success_criteria": str(s.get("success_criteria", "")).strip()})
    steps = steps[: config.MAX_PLAN_STEPS]
    # repair: a coding task must include the coding agent when it is available
    if _CODE_HINT.search(task) and "coding" in ids and not any(s["agent"] == "coding" for s in steps):
        steps.insert(max(0, len(steps) - 1), {"agent": "coding", "raw_deps": [],
                                              "instruction": f"Write and explain the code needed for: {task}",
                                              "success_criteria": "Code is syntactically valid and solves the task."})
        notes.append("added missing coding step")
        steps = steps[: config.MAX_PLAN_STEPS]
    plan = []
    for i, s in enumerate(steps):
        deps = set()
        for d in s.pop("raw_deps"):
            try:
                d = int(d) - 1  # model uses 1-based step numbers
            except (TypeError, ValueError):
                continue
            if 0 <= d < i:
                deps.add(d)
            else:
                notes.append(f"removed invalid dependency {d + 1} from step {i + 1}")
        plan.append({"index": i, **s, "depends_on": sorted(deps)})
    if len(plan) > 1:  # the deliverable must converge every branch
        used = {d for s in plan for d in s["depends_on"]}
        sinks = [s["index"] for s in plan[:-1] if s["index"] not in used]
        missing = [x for x in sinks if x not in plan[-1]["depends_on"]]
        if missing:
            plan[-1]["depends_on"] = sorted(set(plan[-1]["depends_on"]) | set(missing))
            notes.append(f"final step now depends on {[m + 1 for m in missing]}")
    for s in plan:
        if not s["success_criteria"]:
            s["success_criteria"] = "The output directly and correctly completes the instruction."
    return plan, notes


# ---------------------------------------------------------------- scheduler
def scheduler_node(state: FlowState) -> dict:
    _ctx(state["run_id"])
    return {}


def make_router(ctx: RunContext):
    reviewer = _reviewer_enabled(ctx)

    def route(state: FlowState):
        if state.get("pending"):
            return "approval"
        plan, status = state.get("plan", []), state.get("status", {})
        ready = [s for s in plan if status.get(str(s["index"])) == "pending"
                 and all(status.get(str(d)) == "done" for d in s["depends_on"])]
        if ready:
            limit, ram = ctx.parallel_limit()
            batch = ready[:limit]
            ctx.emit("schedule", f"Dispatching step(s) {[s['index'] + 1 for s in batch]}"
                     + (f" in parallel (limit {limit}, {ram} MB free)" if len(batch) > 1 else ""),
                     None, {"steps": [s["index"] for s in batch], "ready": len(ready), "limit": limit,
                            "free_ram_mb": ram})
            results = state.get("results", {})
            return [Send("worker", {
                "run_id": state["run_id"], "task": state["task"], "goal": state.get("goal", ""),
                "step": s, "plan_len": len(plan), "memories": state.get("memories") or [],
                "deps": [results[str(d)] for d in s["depends_on"] if str(d) in results],
            }) for s in batch]
        if any(v != "done" for v in status.values()):
            raise RuntimeError(f"plan deadlock: statuses {status}")
        if reviewer and state.get("reviewed_upto", 0) != len(plan):
            return "reviewer"
        return "finalize"

    return route


# ---------------------------------------------------------------- worker
def worker_node(payload: dict) -> dict:
    ctx = _ctx(payload["run_id"])
    step = payload["step"]
    i, agent_id = step["index"], step["agent"]
    agent = ctx.agents[agent_id]
    ctx.set_step(i, "running")
    ctx.emit("agent_start", step["instruction"], agent_id, {"step": i, "depends_on": step["depends_on"]})
    started = time.time()

    prior = "\n\n".join(f"### Step {r['step'] + 1} ({r['agent']})\n{_clip(r['content'], 1500)}"
                        for r in payload["deps"])
    prior = _untrusted(ctx, "earlier step output", prior, agent_id, i) if prior else "None (this step is independent)."
    cite_hint = ("\nEarlier steps cite web sources as [n]. Keep those [n] markers on every fact you reuse, "
                 "and do not invent new citation numbers." if any(r.get("sources") for r in payload["deps"]) else "")
    calcs: list[dict] = []
    calc_hint = ""
    if _agent_tool(ctx, agent) == "calculator":
        calcs = _calculate(ctx, payload, step, prior)
        assumptions = sorted({c["assumption"] for c in calcs if c.get("assumption")})
        if calcs:
            calc_hint = ("\n\nAuthoritative calculator results (use these exact values; do not recompute):\n"
                         + "\n".join(f"- {c['label']}: {c['expression']} = {c['display']}" if c["ok"]
                                     else f"- {c['label']}: {c['expression']} -> error: {c['error']}" for c in calcs)
                         + ("\nState this assumption in your answer: " + "; ".join(assumptions) if assumptions else ""))
    props: dict[str, Any] = {"summary": {"type": "string"}, "content": {"type": "string"}}
    tool_hint = ""
    tool = _agent_tool(ctx, agent)
    if tool == "run_python":
        props.update({"code": {"type": "string"}, "tests": {"type": "string"}, "run_code": {"type": "boolean"}})
        tool_hint = (
            '\nAlso include "code": a complete standalone Python program that prints its results '
            '(or "" if no code is needed), "tests": plain assert statements that check the code on concrete '
            'inputs (e.g. assert f(2) == 4), and "run_code": true if executing code and tests would verify the '
            "answer. Only these modules may be imported: math, statistics, json, re, itertools, "
            "collections, functools, datetime, random, string, fractions, decimal. No files, no network. "
            "Never invent program output in \"content\"; real output is appended if the code is run."
        )
    elif tool == "wikipedia":
        props["search_query"] = {"type": "string"}
        tool_hint = '\nAlso include "search_query": a short Wikipedia search phrase if looking up facts would help, otherwise "".'
    elif tool == "web_search":
        props = {"search_query": {"type": "string"}, **props}  # first, so a long draft cannot truncate it
        tool_hint = ('\nFirst give "search_query": a short web search phrase (max 10 words) if checking facts against '
                     'current sources would help, otherwise "". If you give a query, keep "content" to a brief draft '
                     '(under 80 words): it will be rewritten from the fetched sources with citations. Never list '
                     'sources or URLs yourself.')
    schema = {"type": "object", "properties": props, "required": list(props)}
    user = (
        f"Overall task:\n{payload['task']}\n\nPlan goal: {payload.get('goal', '')}\n\n"
        f"Your assignment (step {i + 1} of {payload['plan_len']}):\n{step['instruction']}\n"
        f"Success criteria: {step['success_criteria']}\n\n"
        f"Output of the steps you depend on:\n{prior}{calc_hint}{_memory_block(payload.get('memories') or [], 500)}\n{tool_hint}{cite_hint}\n\n"
        'Respond in JSON with "summary" (one sentence describing what you did) and "content" '
        "(your complete output in Markdown). The content must BE the finished work itself "
        "(facts, analysis, code or final text), never a description of what you plan to do."
    )
    out = _llm(ctx, agent_id, user, schema, step=i, validate=_require_content)
    result: dict[str, Any] = {
        "step": i, "agent": agent_id, "instruction": step["instruction"],
        "success_criteria": step["success_criteria"],
        "summary": str(out.get("summary", "")).strip(), "content": str(out.get("content", "")).strip(),
        "started_at": started, "finished_at": time.time(), "tool": None,
    }
    srcs = list({src["url"]: src for r in payload["deps"] for src in r.get("sources") or []}.values())
    if srcs:
        result["sources"] = srcs  # carried forward so citations in later steps can be verified
        _cite_step(ctx, result, srcs)
    if calcs:
        result["calculations"] = calcs
        result["content"] += "\n\n**Calculations (deterministic calculator):**\n" + "\n".join(
            f"- {c['label']}: `{c['expression']}` = **{c['display']}**" if c["ok"] else
            f"- {c['label']}: `{c['expression']}` → error: {c['error']}" for c in calcs)
    pending = None
    if tool == "run_python":
        code = str(out.get("code", "")).strip()
        tests = str(out.get("tests", "")).strip()
        if code:
            result["code"] = code
            if tests:
                result["tests"] = tests
            if out.get("run_code"):
                try:
                    validate_python(code + "\n" + tests)
                    pending = {"tool": "run_python", "payload": {"code": code, "tests": tests}}
                except ToolRejected as e:
                    result["tool"] = {"name": "run_python", "status": "blocked", "error": str(e)}
                    ctx.emit("tool_blocked", f"Code blocked by policy: {e}", agent_id)
    elif tool in ("wikipedia", "web_search"):
        q = re.sub(r"\s+", " ", str(out.get("search_query", ""))).strip()[:200]
        if q:
            pending = {"tool": tool, "payload": {"query": q}}

    status = "done"
    if pending:
        pending.update({"agent": agent_id, "step": i, "label": TOOLS[pending["tool"]]["label"],
                        "external": TOOLS[pending["tool"]]["external"]})
        result["tool"] = {"name": pending["tool"], "status": "awaiting_approval", "payload": pending["payload"]}
        status = "awaiting_approval"
    ctx.set_step(i, status, result)
    ctx.emit("agent_end", result["summary"] or "Step complete", agent_id,
             {"step": i, "chars": len(result["content"]), "seconds": round(result["finished_at"] - started, 1)})
    upd: dict[str, Any] = {"results": {str(i): result}, "status": {str(i): status}}
    if pending:
        upd["pending"] = {str(i): pending}
    return upd


def _calculate(ctx: RunContext, payload: dict, step: dict, prior: str) -> list[dict]:
    """Phase 1 of a calculator step: the model lists expressions, the calculator evaluates them."""
    i = step["index"]
    schema = {"type": "object", "properties": {"calculations": {"type": "array", "maxItems": 8, "items": {
        "type": "object", "properties": {"label": {"type": "string"}, "expression": {"type": "string"}},
        "required": ["label", "expression"]}}}, "required": ["calculations"]}
    user = (
        f"Task:\n{payload['task']}\n\nYour assignment:\n{step['instruction']}\n\nInput from earlier steps:\n"
        f"{_clip(prior, 2500)}\n\nList every arithmetic calculation this assignment needs, as plain expressions "
        "using only numbers from the task and + - * / ** ( ) %, for example (180 - 90) / 90 * 100. "
        "Do NOT compute the results yourself. Return an empty list if no arithmetic is needed.\n"
        'Respond in JSON: {"calculations": [{"label": "what it computes", "expression": "..."}]}'
    )
    out = _llm(ctx, step["agent"], user, schema, step=i)
    calcs = run_calculations(out.get("calculations") or [])
    check = qcheck.validate(calcs, payload["task"])
    if check["grounding"] or check["mismatch"]:
        # one corrective retry: tell the model exactly which formula does not fit the question
        problems = check["grounding"] + [m.split(":")[0] + " is not computed by any formula" for m in check["mismatch"]]
        ctx.emit("formula_check", "Formulas do not match the question; asking for corrected formulas", step["agent"],
                 {"step": i, "problems": problems})
        retry = user + ("\n\nYour previous formulas were checked against the question and are wrong:\n- "
                        + "\n- ".join(problems) + "\nRe-read the question: use only its numbers, the right base "
                        "for percentages, and consistent time units (e.g. a monthly price x 12 for a year).")
        calcs2 = run_calculations((_llm(ctx, step["agent"], retry, schema, step=i).get("calculations") or []))
        check2 = qcheck.validate(calcs2, payload["task"])
        if len(check2["mismatch"]) + len(check2["grounding"]) <= len(check["mismatch"]) + len(check["grounding"]):
            calcs, check = calcs2, check2
    if check["mismatch"]:  # still wrong: the deterministic reference formula becomes authoritative
        for r in check["reference"]:
            if not any(qcheck._close(c["value"], r["value"]) for c in calcs if c.get("ok")):
                calcs.append({"label": r["label"] + " [reference formula]", "expression": r["expression"], "ok": True,
                              "value": r["value"], "display": fmt(r["value"]), "assumption": r["assumption"],
                              "reference": True})
    for r in check["reference"]:
        for c in calcs:
            if c.get("ok") and qcheck._close(c["value"], r["value"]):
                c.setdefault("assumption", r["assumption"])
    if calcs:
        ctx.emit("tool_result", f"Calculator evaluated {sum(c['ok'] for c in calcs)}/{len(calcs)} expressions",
                 step["agent"], {"tool": "calculator", "step": i, "result": calcs})
    ctx.emit("formula_check", "Formulas validated against the question" if not check["mismatch"] and not check["grounding"]
             else "Formula problems remain; reference formulas added", step["agent"],
             {"step": i, "reference": check["reference"], "grounding": check["grounding"], "mismatch": check["mismatch"]})
    return calcs


def _require_sentences(data: dict) -> None:
    if len(str(data.get("answer", "")).split()) < 6:
        raise ValueError('"answer" must be complete sentences (2 to 5), each ending with its source number like [1]')


def _require_content(data: dict) -> None:
    body = re.sub(r"```[a-zA-Z]*|\s", "", str(data.get("content", "")))
    if len(body) < 20:
        raise ValueError('"content" was empty or trivial; it must contain your full output')


# ---------------------------------------------------------------- approval
def approval_node(state: FlowState) -> dict:
    """Human-in-the-loop gate. `interrupt` pauses (and checkpoints) the graph until resumed."""
    key = sorted(state["pending"], key=int)[0]
    action = state["pending"][key]
    decision = interrupt(action)  # resume value: {"approved": bool, "reason": str}
    ctx = _ctx(state["run_id"])
    res = dict(state["results"][key])
    agent = action["agent"]
    tool_rec: dict[str, Any] = {"name": action["tool"], "payload": action["payload"]}
    denied = _authorize(ctx, action) if decision.get("approved") else None
    if denied:
        tool_rec.update(status="blocked", error=f"unauthorized tool execution refused: {denied}")
        ctx.emit("tool_unauthorized", tool_rec["error"], agent, {"tool": action["tool"], "step": action["step"]})
    elif decision.get("approved"):
        akey = actions.action_key(ctx.run_id, action)
        claim = actions.claim(akey, ctx.run_id, action)   # at-most-once execution across retries/restarts
        if claim["state"] == "done":
            tool_rec.update(status="executed", result=claim["result"], reused=True)
            ctx.emit("tool_reused", "Tool already executed; reusing recorded result (no duplicate run)", agent,
                     {"tool": action["tool"], "action_key": akey})
        elif claim["state"] == "in_doubt":
            tool_rec.update(status="error", error="A previous execution of this exact action was interrupted; "
                                                  "not re-running it to avoid a duplicate action")
            ctx.emit("tool_error", tool_rec["error"], agent, {"action_key": akey})
        else:
            ctx.emit("tool_start", action["label"], agent, {"tool": action["tool"], "step": action["step"]})
            try:
                output = execute_tool(action["tool"], action["payload"])
                tool_rec.update(status="executed", result=output)
                actions.finish(akey, "executed", output)
                ctx.emit("tool_result", "Tool finished" if output.get("ok") else "Tool reported an error",
                         agent, {"tool": action["tool"], "result": output})
            except ToolRejected as e:
                tool_rec.update(status="blocked", error=str(e))
                actions.finish(akey, "failed", {"error": str(e)})
                ctx.emit("tool_blocked", str(e), agent)
            except Exception as e:  # network errors etc.
                tool_rec.update(status="error", error=f"{type(e).__name__}: {e}")
                actions.finish(akey, "failed", {"error": tool_rec["error"]})
                ctx.emit("tool_error", tool_rec["error"], agent)
        if tool_rec["status"] == "executed":
            out = tool_rec["result"]
            if action["tool"] == "run_python":
                tests_txt = ("" if not out.get("tests_run") else
                             f", unit tests {'passed' if out.get('tests_passed') else 'FAILED'}")
                res["content"] += (f"\n\n**Execution output** (exit code {out['exit_code']}{tests_txt}, OS-isolated sandbox):\n```\n"
                                   f"{(out['stdout'] or '') + (out['stderr'] or '') or '(no output)'}\n```")
            elif action["tool"] == "web_search":
                taken = {s["id"] for k2, r2 in state["results"].items() if k2 != key for s in r2.get("sources") or []}
                _apply_web_sources(ctx, res, out, state["task"], taken)
            else:
                srcs = "\n".join(f"- **{p['title']}**: {_clip(security.neutralise(p['extract'])[0], 600)} ({p['url']})"
                                 for p in out.get("pages", [])) or "- No matching articles found."
                res["content"] += f"\n\n**Wikipedia sources** (query: {out.get('query')}):\n{srcs}"
    else:
        tool_rec.update(status="rejected", reason=decision.get("reason", ""))
        ctx.emit("tool_rejected", "Human rejected the tool request", agent)
    res["tool"] = tool_rec
    ctx.set_step(int(key), "done", res)
    return {"results": {key: res}, "status": {key: "done"}, "pending": {key: None}}


def _authorize(ctx: RunContext, action: dict) -> str | None:
    """Defence in depth before any tool runs: the approval must exist in the database, be approved,
    belong to this run and match this exact action; the tool must be the agent's configured tool and
    still be permitted; and the payload is re-validated. Returns a reason to refuse, or None."""
    rows = db.query("SELECT * FROM approvals WHERE run_id=? AND status='approved'", (ctx.run_id,))
    if not any((r["payload"] or {}).get("step") == action.get("step") and r["tool"] == action.get("tool")
               and (r["payload"] or {}).get("payload") == action.get("payload") for r in rows):
        return "no matching human approval is recorded for this exact action"
    agent = ctx.agents.get(action.get("agent"), {})
    if agent.get("tool") != action.get("tool") or _agent_tool(ctx, agent) != action.get("tool"):
        return f"tool '{action.get('tool')}' is not enabled for agent '{action.get('agent')}'"
    if action["tool"] not in TOOLS:
        return "unknown tool"
    p = action.get("payload") or {}
    try:
        if action["tool"] == "run_python":
            validate_python(str(p.get("code", "")) + "\n" + str(p.get("tests", "")))
        elif not (isinstance(p.get("query"), str) and 0 < len(p["query"]) <= 200):
            return "invalid query payload"
    except ToolRejected as e:
        return f"payload failed re-validation: {e}"
    return None


_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[*(\"'])|\n+")
_CITE = re.compile(r"\[(\d{1,2})\]")


def verify_citations(text: str, sources: list[dict]) -> dict:
    """Each sentence carrying [n] must be supported by source n: >=50% of its content words and every
    number it states must appear in that source's fetched text."""
    by_id = {s["id"]: _norm(s.get("text") or s.get("excerpt") or s.get("snippet") or "") for s in sources}
    items = []
    for sent in _SENT.split(text or ""):
        ids = [int(x) for x in _CITE.findall(sent)]
        if not ids:
            continue
        body = _norm(_CITE.sub("", sent))
        words = [w for w in re.findall(r"[a-z][a-z0-9]{3,}", body) if w not in _STOP]
        nums = re.findall(r"\d+(?:\.\d+)?", body)
        best, ok = 0.0, False
        for n in ids:
            src = by_id.get(n)
            if src is None:
                continue
            cover = sum(w in src for w in words) / len(words) if words else 0.0
            best = max(best, cover)
            ok = ok or (cover >= 0.5 and all(x in src for x in nums))
        items.append({"sentence": sent.strip()[:300], "cites": ids, "verified": ok, "coverage": round(best, 2),
                      "invalid_ids": [n for n in ids if n not in by_id]})
    return {"cited": len(items), "verified": sum(i["verified"] for i in items),
            "invalid": sum(bool(i["invalid_ids"]) for i in items), "items": items}


def _support(sentence: str, src_norm: str) -> tuple[bool, float]:
    body = _norm(_CITE.sub("", sentence))
    words = [w for w in re.findall(r"[a-z][a-z0-9]{3,}", body) if w not in _STOP]
    nums = re.findall(r"\d+(?:\.\d+)?", body)
    cover = sum(w in src_norm for w in words) / len(words) if words else 0.0
    return cover >= 0.5 and all(x in src_norm for x in nums), cover


def attribute_citations(text: str, sources: list[dict], flag_unsupported: bool = True) -> tuple[str, int, int]:
    """Small models often omit [n] markers. For each factual sentence without one, attach the source that
    deterministically supports it, or flag it as unsupported. Returns (text, attributed, unsupported)."""
    by_id = {s["id"]: _norm(s.get("text") or "") for s in sources if s.get("text")}
    attributed = unsupported = 0
    out = text
    for sent in _SENT.split(text or ""):
        st = sent.strip()
        if not st or _CITE.search(st) or st.startswith(("#", "**Sources", "-", "|", "_")) or len(st.split()) < 5:
            continue
        best = max(((n, *_support(st, src)) for n, src in by_id.items()), key=lambda t: (t[1], t[2]), default=None)
        if best and best[1]:
            new = re.sub(r"([.!?]?)$", lambda m: f" [{best[0]}]{m.group(1)}", st, count=1)
            attributed += 1
        elif flag_unsupported:
            new = st + " *(not supported by the sources)*"
            unsupported += 1
        else:
            continue
        out = out.replace(st, new, 1)
    return out, attributed, unsupported


def _cite_step(ctx: RunContext, result: dict, sources: list[dict]) -> None:
    """A step that builds on cited research (usually the final deliverable) is verified too: claims the
    model cited must be supported by that source, supported uncited sentences get their citation attached,
    and model-cited sentences that fail are marked."""
    parts = re.split(r"(```.*?```)", result["content"], flags=re.S)  # never touch code blocks
    attributed = 0
    for k in range(0, len(parts), 2):
        parts[k], a, _ = attribute_citations(parts[k], sources, flag_unsupported=False)
        attributed += a
    text = "".join(parts)
    cv = verify_citations(text, sources)
    for it in cv["items"]:
        if not it["verified"] and it["sentence"] in text:
            text = text.replace(it["sentence"], it["sentence"] + " *(unverified)*", 1)
    cv.update(attributed=attributed, unsupported=0)
    result["content"], result["citations"] = text, cv
    ctx.emit("citations", f"Step {result['step'] + 1}: {cv['verified']}/{cv['cited']} cited sentences verified against "
             f"fetched sources" + (f" ({attributed} attached by the verifier)" if attributed else ""), result["agent"],
             {"step": result["step"], **{k: cv[k] for k in ("cited", "verified", "invalid", "attributed")}})


def _sources_md(sources: list[dict], cv: dict | None = None) -> str:
    lines = []
    for s in sources:
        flag = "fetched, snippet confirmed on page" if s.get("verified") else (
            "fetched" if s.get("fetched") else f"not fetched: {s.get('error', 'unavailable')}")
        lines.append(f"[{s['id']}] {s['title'] or s['domain']} - {s['url']} ({flag})")
    head = "**Sources**"
    if cv and cv["cited"]:
        head += f" - {cv['verified']}/{cv['cited']} cited sentences verified against the source text"
    return head + ":\n" + "\n".join(f"- {line}" for line in lines)


def _apply_web_sources(ctx: RunContext, res: dict, out: dict, task: str, taken: set[int] | None = None) -> None:
    """Rewrite the research answer from fetched sources with [n] citations, then verify every citation."""
    base = max(taken or {0})  # source numbers stay unique across research steps of one run
    out = {**out, "sources": [{**s, "id": base + n} for n, s in enumerate(out.get("sources", []), start=1)]}
    sources = [s for s in out.get("sources", []) if s.get("fetched")]
    flagged = sum(len(s.get("injection_flags") or []) for s in out.get("sources", []))
    if flagged:
        ctx.emit("injection_flagged", f"Removed {flagged} instruction-like passage(s) from fetched web pages",
                 res["agent"], {"step": res["step"], "source": "web"})
    if out.get("rejected_urls"):
        ctx.emit("url_blocked", f"Skipped {len(out['rejected_urls'])} unsafe result URL(s)", res["agent"],
                 {"urls": out["rejected_urls"]})
    keep = [{k: s.get(k) for k in ("id", "title", "url", "domain", "fetched", "verified", "error")}
            | {"text": (s.get("text") or "")[:4000]} for s in out.get("sources", [])]
    res["sources"] = keep
    if not sources:
        res["content"] += "\n\n_Web search returned no fetchable sources; the answer above is uncited._"
        return
    docs = "\n\n".join(f"[{s['id']}] {s['title']} ({s['domain']})\n{_clip(s['text'], 1400)}" for s in sources)
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}
    user = (f"Task:\n{task}\n\nAssignment: {res['instruction']}\n\nNumbered sources:\n"
            f"{security.wrap_untrusted('web sources', docs)}\n\n"
            "Write 2 to 5 complete sentences in Markdown that carry out the assignment, using ONLY facts stated in "
            "these sources (never a one-word answer). End every factual sentence with "
            "the number of the source that states it, like [1] or [2]. Copy names, dates and numbers exactly as the "
            "source gives them. If the sources do not answer something, say so instead of guessing.\n"
            'Respond in JSON: {"answer": "..."}')
    try:
        answer = str(_llm(ctx, res["agent"], user, schema, step=res["step"],
                          validate=_require_sentences).get("answer", "")).strip()
    except Exception as e:  # keep the uncited answer rather than fail the run
        if isinstance(e, (KeyboardInterrupt,)) or type(e).__name__ in ("Cancelled", "LimitExceeded"):
            raise
        answer = ""
        ctx.emit("tool_error", f"Citation synthesis failed: {e}", res["agent"])
    attributed = unsupported = 0
    if answer:
        answer, attributed, unsupported = attribute_citations(answer, keep)
    cv = verify_citations(answer, keep) if answer else {"cited": 0, "verified": 0, "invalid": 0, "items": []}
    cv.update(attributed=attributed, unsupported=unsupported)
    cv["cited"] += unsupported  # an unsupported factual claim counts as a failed citation
    for it in cv["items"]:
        if not it["verified"]:
            answer = answer.replace(it["sentence"], it["sentence"] + " *(unverified)*", 1)
    res["citations"] = cv
    if not answer:
        res["content"] += "\n\n_Citation synthesis failed: the text above is the agent's uncited draft._"
    res["content"] = (answer or res["content"]) + "\n\n" + _sources_md(keep, cv)
    ctx.emit("citations", f"{cv['verified']}/{cv['cited']} factual sentences verified against fetched sources"
             + (f" ({attributed} citation(s) attached by the verifier)" if attributed else ""),
             res["agent"], {"step": res["step"], **{k: cv[k] for k in ("cited", "verified", "invalid")}})


# ---------------------------------------------------------------- reviewer
_META = re.compile(r"^\s*(i will|i'll|i am going to|we will|here is what i will|the task is to)\b", re.I)
_STOP = set("the a an and or of to in for on with is are be by that this it as at from which what how why "
            "write explain give make create using use your about into than then them their there these those "
            "should would could must will can".split())


def automated_checks(task: str, deliverable: str, results: list[dict]) -> list[dict]:
    """Deterministic evidence the reviewer cannot argue with."""
    checks = []
    body = re.sub(r"\s", "", deliverable)
    checks.append({"name": "non_empty", "passed": len(body) >= 40, "detail": f"{len(body)} non-space chars"})
    checks.append({"name": "not_a_plan", "passed": not _META.search(deliverable),
                   "detail": "deliverable is finished work, not a statement of intent"})
    words = {w for w in re.findall(r"[a-z][a-z0-9]{3,}", task.lower()) if w not in _STOP}
    if words:
        hit = {w for w in words if w in deliverable.lower()}
        ratio = len(hit) / len(words)
        checks.append({"name": "covers_task_terms", "passed": ratio >= 0.3, "advisory": True,
                       "detail": f"{len(hit)}/{len(words)} key task terms present (heuristic, non-blocking)"})
    blocks = re.findall(r"```(?:python|py)\s*\n(.*?)```", deliverable, re.S)
    if blocks:
        errs = []
        for b in blocks:
            try:
                ast.parse(b)
            except SyntaxError as e:
                errs.append(f"line {e.lineno}: {e.msg}")
        checks.append({"name": "python_syntax", "passed": not errs,
                       "detail": "; ".join(errs) or f"{len(blocks)} code block(s) parse"})
    for r in results:
        t = r.get("tool") or {}
        if t.get("name") == "run_python" and t.get("status") == "executed":
            ec = t["result"].get("exit_code")
            checks.append({"name": f"code_execution_step_{r['step'] + 1}", "passed": ec == 0, "measurable": True,
                           "detail": f"sandbox exit code {ec}"})
            if t["result"].get("tests_run"):
                checks.append({"name": f"unit_tests_step_{r['step'] + 1}", "passed": bool(t["result"].get("tests_passed")),
                               "measurable": True, "detail": "agent-written tests executed in sandbox"})
    # task constraints, arithmetic and calculator usage (all deterministic)
    codes = [r["code"] for r in results if r.get("code")]
    checks += validators.check_constraints(validators.extract_constraints(task), deliverable, codes)
    checks += validators.check_equations(deliverable)
    calcs = [c for r in results for c in r.get("calculations") or []]
    checks += validators.check_calculations_used(calcs, deliverable)
    refs = qcheck.reference(task)
    if refs:  # the answer must carry the values implied by the question's own formula
        miss = [r for r in refs if not validators.number_in_text(r["value"], deliverable)]
        checks.append({"name": "formula_matches_question", "passed": not miss, "measurable": True,
                       "detail": ("missing " + "; ".join(f"{r['label']} = {fmt(r['value'])}" for r in miss)) if miss
                       else f"{len(refs)} value(s) from the question's reference formula present"})
    grounding = qcheck.grounding_issues([c for c in calcs if not c.get("reference")], task)
    if calcs and grounding:
        checks.append({"name": "calculations_grounded", "passed": False, "advisory": True, "detail": grounding[0]})
    for n, r in enumerate(results):
        cv = r.get("citations")
        if cv is None:
            continue
        final = n == len(results) - 1
        if not final and any(x.get("citations") for x in results[n + 1:]) and r.get("tool") is None:
            continue  # intermediate non-research steps are superseded by the final-answer check
        ok = cv["cited"] > 0 and cv["invalid"] == 0 and cv["verified"] / cv["cited"] >= 0.7
        checks.append({"name": "final_answer_citations" if final else f"citations_verified_step_{r['step'] + 1}",
                       "passed": ok, "measurable": True,
                       "detail": (f"{cv['verified']}/{cv['cited']} cited sentences supported by their source"
                                  + (f", {cv['invalid']} cite a non-existent source" if cv["invalid"] else "")
                                  + ("" if cv["cited"] else "; the answer cites none of the fetched sources"))})
    return checks


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[`*_#>]", "", s.lower())).strip()


def verify_evidence(quote: str, sources: list[str]) -> bool:
    """Evidence must actually appear in the deliverable/tool output (exact or ≥70% token overlap)."""
    q = _norm(quote)
    if len(q) < 8:
        return False
    joined = " ".join(_norm(s) for s in sources)
    if q in joined:
        return True
    toks = [t for t in re.findall(r"[a-z0-9]{4,}", q)]
    return bool(toks) and sum(t in joined for t in toks) / len(toks) >= 0.7


def decide(checks: list[dict], criteria: list[dict], model_ok: bool) -> tuple[bool, str]:
    """Measurable evidence decides; the model's opinion only breaks ties when nothing is measurable."""
    hard = [c for c in checks if not c.get("advisory")]
    failed = [c["name"] for c in hard if not c["passed"]]
    if failed:
        return False, f"failed measurable checks: {', '.join(failed)}"
    measured = [c for c in hard if c.get("measurable")]
    verified = sum(1 for c in criteria if c["verified"])
    half = bool(criteria) and verified * 2 >= len(criteria)
    if measured:
        if model_ok or half:
            return True, f"{len(measured)} measurable check(s) passed"
        return False, "measurable checks passed but the reviewer rejected it and no criterion was verified"
    if model_ok and half:
        return True, f"no measurable checks; model approved with {verified}/{len(criteria)} criteria verified"
    return False, f"no measurable checks; model {'approved' if model_ok else 'rejected'}, {verified}/{len(criteria)} criteria verified"


def reviewer_node(state: FlowState) -> dict:
    ctx = _ctx(state["run_id"])
    plan = state["plan"]
    results = [state["results"][str(s["index"])] for s in plan if str(s["index"]) in state["results"]]
    final = results[-1]
    ctx.emit("agent_start", "Reviewing the deliverable against evidence", "reviewer")
    checks = automated_checks(state["task"], final["content"], results)
    evidence_sources = [final["content"]] + [s.get("text", "") for r in results for s in r.get("sources") or []] + [
        str((r.get("tool") or {}).get("result", "")) for r in results if (r.get("tool") or {}).get("status") == "executed"]
    criteria = [plan[-1]["success_criteria"]] + [
        s["success_criteria"] for s in plan[:-1] if s["agent"] in ("coding", "analysis")][:2]
    crit_txt = "\n".join(f"{i + 1}. {c}" for i, c in enumerate(criteria))
    check_txt = "\n".join(f"- {c['name']}: {'PASS' if c['passed'] else 'FAIL'} ({c['detail']})" for c in checks)
    tool_txt = "\n".join(
        f"- step {r['step'] + 1} {r['tool']['name']}: {r['tool']['status']}"
        + (f", exit code {r['tool']['result'].get('exit_code')}" if r['tool'].get('result', {}).get('exit_code') is not None else "")
        for r in results if r.get("tool")) or "- none"
    schema = {
        "type": "object",
        "properties": {
            "criteria": {"type": "array", "items": {"type": "object", "properties": {
                "number": {"type": "integer"}, "met": {"type": "boolean"}, "evidence": {"type": "string"}},
                "required": ["number", "met", "evidence"]}},
            "approved": {"type": "boolean"}, "score": {"type": "integer"}, "feedback": {"type": "string"},
        },
        "required": ["criteria", "approved", "score", "feedback"],
    }
    user = (
        f"Task:\n{state['task']}\n\nDeliverable (from the {final['agent']} agent):\n{_clip(final['content'], 3500)}\n\n"
        f"Success criteria to verify:\n{crit_txt}\n\nAutomated checks (already measured, trust these):\n{check_txt}\n\n"
        f"Tool results:\n{tool_txt}\n\n"
        f"For EACH numbered criterion (1 to {len(criteria)}) decide met true/false and give as evidence an EXACT "
        "short quote (one sentence or less) copied word-for-word from the deliverable that proves it (\"\" if not "
        "met). Do not describe the deliverable; quote it. Do not approve if a criterion is not met.\n"
        'Respond in JSON: {"criteria": [{"number": 1, "met": true, "evidence": "..."}], '
        '"approved": true|false, "score": <1-10>, "feedback": "<specific fixes, or none>"}'
    )
    out = _llm(ctx, "reviewer", user, schema)
    # Only the criteria we asked about count; a criterion the model skipped stays unverified.
    answers: dict[int, dict] = {}
    for c in out.get("criteria") or []:
        n = c.get("number")
        if isinstance(n, int) and 1 <= n <= len(criteria) and n not in answers:
            answers[n] = c
    verified = []
    for n, text in enumerate(criteria, start=1):
        c = answers.get(n, {})
        ev = str(c.get("evidence", ""))
        ok = bool(c.get("met")) and verify_evidence(ev, evidence_sources)
        verified.append({"criterion": text[:300], "claimed_met": bool(c.get("met")), "evidence": ev[:400],
                         "verified": ok, "answered": n in answers})
    model_ok = bool(out.get("approved"))
    approved, basis = decide(checks, verified, model_ok)
    score = out.get("score")
    score = max(1, min(10, score)) if isinstance(score, int) else None
    if score and not approved:
        score = min(score, 6)
    problems = [f"{c['name']} failed ({c['detail']})" for c in checks if not c["passed"] and not c.get("advisory")] + [
        f"criterion not verified: {v['criterion']}" for v in verified if not v["verified"]]
    feedback = str(out.get("feedback", "")).strip()
    if problems:
        feedback = (feedback + " | " if feedback and feedback.lower() != "none" else "") + "; ".join(problems)
    review = {"approved": approved, "model_approved": model_ok, "decision_basis": basis, "score": score, "feedback": feedback,
              "checks": checks, "criteria": verified, "revision": state.get("revisions", 0)}
    update: dict[str, Any] = {"review": review, "reviewed_upto": len(plan)}
    if not approved and state.get("revisions", 0) < config.MAX_REVISIONS:
        idx = len(plan)
        new_plan = plan + [{
            "index": idx, "agent": final["agent"], "revision": True, "depends_on": [final["step"]],
            "success_criteria": plan[-1]["success_criteria"],
            "instruction": f"Revise the deliverable from step {final['step'] + 1} to fix these problems: {feedback}",
        }]
        update.update(plan=new_plan, status={str(idx): "pending"}, revisions=state.get("revisions", 0) + 1)
        ctx.set_plan(ctx.plan + [{**new_plan[-1], "status": "pending"}])
        msg = f"Changes requested ({basis}); sending back to {final['agent']}"
    else:
        msg = f"{'Approved' if approved else 'Not approved; revision limit reached'} ({basis}; score {score}, " \
              f"{sum(c['passed'] for c in checks)}/{len(checks)} checks, " \
              f"{sum(v['verified'] for v in verified)}/{len(verified)} criteria verified)"
    ctx.emit("review", msg, "reviewer", review)
    ctx.emit("agent_end", msg, "reviewer")
    db.update("runs", ctx.run_id, {"review": review})
    return update


# ---------------------------------------------------------------- finalize
def finalize_node(state: FlowState) -> dict:
    ctx = _ctx(state["run_id"])
    plan = state["plan"]
    results = [state["results"][str(s["index"])] for s in plan if str(s["index"]) in state["results"]]
    final = results[-1]["content"]
    if results[-1]["agent"] != "coding":
        for r in results:
            if r.get("code") and r["code"] not in final:
                final += f"\n\n---\n**Code from step {r['step'] + 1} ({r['agent']}):**\n```python\n{r['code']}\n```"
    srcs = {s["id"]: s for r in results for s in r.get("sources") or []}
    if srcs and "**Sources**" not in final:
        final += "\n\n---\n" + _sources_md(list(srcs.values()))
    ctx.emit("final", "Final output ready", "supervisor", {"chars": len(final)})
    db.update("runs", ctx.run_id, {"final_output": final})
    return {"final_output": final}


# ---------------------------------------------------------------- graph
def build_graph(ctx: RunContext, checkpointer):
    reviewer = _reviewer_enabled(ctx)
    g = StateGraph(FlowState)
    g.add_node("supervisor", supervisor_node)
    g.add_node("scheduler", scheduler_node)
    g.add_node("worker", worker_node)
    g.add_node("approval", approval_node)
    if reviewer:
        g.add_node("reviewer", reviewer_node)
    g.add_node("finalize", finalize_node)
    dests = ["worker", "approval", "finalize"] + (["reviewer"] if reviewer else [])
    g.add_edge(START, "supervisor")
    g.add_edge("supervisor", "scheduler")
    g.add_conditional_edges("scheduler", make_router(ctx), dests)
    g.add_edge("worker", "scheduler")
    g.add_edge("approval", "scheduler")
    if reviewer:
        g.add_edge("reviewer", "scheduler")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
