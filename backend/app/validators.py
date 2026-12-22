"""Deterministic validation of deliverables: task constraints, arithmetic, calculator usage, code."""
from __future__ import annotations

import ast
import json
import re

from . import calc

_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10}


def _n(tok: str) -> int:
    return _NUM_WORDS.get(tok.lower()) or int(tok)


def strip_code(text: str) -> str:
    return re.sub(r"```.*?```", " ", text, flags=re.S)


def word_count(text: str) -> int:
    body = re.sub(r"[#*_>`|]", " ", strip_code(text))
    return len(re.findall(r"[A-Za-z0-9][\w'’-]*", body))


def paragraphs(text: str) -> int:
    blocks = [b.strip() for b in re.split(r"\n\s*\n", strip_code(text)) if b.strip()]
    return sum(1 for b in blocks if not re.match(r"^(#{1,6}\s|[-*•]\s|\d+\.\s|\|)", b) and word_count(b) >= 8)


# ------------------------------------------------------------------ constraints from the task text
def extract_constraints(task: str) -> list[dict]:
    t = task
    out: list[dict] = []
    m = re.search(r"\b(under|fewer than|less than|no more than|at most|maximum of|max(?:imum)?|within|not exceed(?:ing)?)\s+(\d+)\s+words", t, re.I)
    if m:
        strict = m.group(1).lower() in ("under", "fewer than", "less than")
        out.append({"type": "max_words", "value": int(m.group(2)), "strict": strict})
    m = re.search(r"\b(?:at least|minimum of|no fewer than)\s+(\d+)\s+words", t, re.I)
    if m:
        out.append({"type": "min_words", "value": int(m.group(1))})
    m = re.search(r"\b(?:in|using|with|write)\s+(one|two|three|four|five|\d+)\s+(?:short\s+|brief\s+)?paragraphs?\b", t, re.I)
    if m:
        out.append({"type": "paragraphs", "value": _n(m.group(1))})
    for sent in re.split(r"(?<=[.!?])\s+", t):
        if re.search(r"\b(mention|include|contain|use the (?:word|phrase|term)s?)\b", sent, re.I):
            for q in re.findall(r"['\"‘“]([^'\"’”]{2,60})['\"’”]", sent):
                out.append({"type": "contains", "value": q})
    m = re.search(r"\b(?:start|begin)s?\s+with\s+(?:a\s+line\s+)?(?:(?:beginning|starting)\s+(?:with\s+)?)?['\"‘“]([^'\"’”]{1,40})['\"’”]", t, re.I)
    if m:
        out.append({"type": "starts_with", "value": m.group(1)})
    if re.search(r"\b(?:in|as|valid|return)\s+(?:a\s+)?json\b|\bjson\s+(?:object|format|array)\b", t, re.I):
        out.append({"type": "json"})
    if re.search(r"\bbullet(?:ed)?[\s-]*(?:points?|list)\b|\bas a (?:bulleted )?list\b", t, re.I):
        out.append({"type": "bullets"})
    if re.search(r"\b(?:as|in|using)\s+a\s+(?:markdown\s+)?table\b", t, re.I):
        out.append({"type": "table"})
    if re.search(r"\b(function|method)\b", t, re.I):
        for name in re.findall(r"`([A-Za-z_]\w*)\s*\([^`]*\)`", t):
            out.append({"type": "defines_function", "value": name})
    return out


def _first_line(text: str) -> str:
    for line in text.splitlines():
        s = re.sub(r"^[\s*_#>]+", "", line).strip()
        if s:
            return s
    return ""


def code_blocks(text: str) -> list[str]:
    return re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, re.S)


def check_constraints(constraints: list[dict], text: str, extra_code: list[str] | None = None) -> list[dict]:
    checks = []
    words = word_count(text)
    for c in constraints:
        t, v = c["type"], c.get("value")
        if t == "max_words":
            ok = words < v if c.get("strict") else words <= v
            checks.append({"name": "word_limit", "passed": ok, "detail": f"{words} words (limit {'<' if c.get('strict') else '≤'}{v})"})
        elif t == "min_words":
            checks.append({"name": "min_words", "passed": words >= v, "detail": f"{words} words (minimum {v})"})
        elif t == "paragraphs":
            n = paragraphs(text)
            checks.append({"name": "paragraph_count", "passed": n == v, "detail": f"{n} paragraphs (required {v})"})
        elif t == "contains":
            checks.append({"name": f"mentions '{v}'", "passed": v.lower() in text.lower(), "detail": "present" if v.lower() in text.lower() else "missing"})
        elif t == "starts_with":
            first = _first_line(text)
            checks.append({"name": "starts_with", "passed": first.lower().startswith(v.lower()), "detail": f"first line: {first[:60]!r}"})
        elif t == "json":
            cand = re.findall(r"```(?:json)?\s*\n(.*?)```", text, re.S) or [text]
            ok = False
            for s in cand:
                try:
                    json.loads(s.strip())
                    ok = True
                    break
                except ValueError:
                    pass
            checks.append({"name": "valid_json", "passed": ok, "detail": "parses as JSON" if ok else "no parseable JSON"})
        elif t == "bullets":
            n = len(re.findall(r"^\s*(?:[-*•]|\d+\.)\s+\S", strip_code(text), re.M))
            checks.append({"name": "bullet_list", "passed": n >= 2, "detail": f"{n} list items"})
        elif t == "table":
            ok = re.search(r"^\s*\|?\s*:?-{3,}", text, re.M) is not None and "|" in text
            checks.append({"name": "markdown_table", "passed": ok, "detail": "table found" if ok else "no table"})
        elif t == "defines_function":
            sources = code_blocks(text) + (extra_code or [])
            ok = False
            for src in sources:
                try:
                    ok = any(isinstance(n, ast.FunctionDef) and n.name == v for n in ast.walk(ast.parse(src)))
                except SyntaxError:
                    continue
                if ok:
                    break
            checks.append({"name": f"defines {v}()", "passed": ok, "detail": "function defined" if ok else "not found in code"})
    for ch in checks:
        # static code facts are required but not sufficient evidence that code works
        ch["measurable"] = not ch["name"].startswith("defines ")
    return checks


# ------------------------------------------------------------------ arithmetic in the text
_EQ = re.compile(r"(?P<lhs>[\(\$]?\s*\d[\d,\.\s\$%]*(?:\s*[-+*/×÷x^]\s*[\(\$]?\s*[\d,\.]+[\)%]*)+\)?)\s*=\s*\$?\s*(?P<rhs>-?\d[\d,]*(?:\.\d+)?)\s*(?P<pct>%)?")


def check_equations(text: str) -> list[dict]:
    """Recompute every explicit 'a op b = c' statement in the text."""
    bad, n = [], 0
    for m in _EQ.finditer(strip_code(text)):
        lhs = m.group("lhs").strip()
        if not re.search(r"\d\s*[-+*/×÷x^]\s*[\(\$]?\s*\d", lhs):
            continue
        try:
            val = calc.evaluate(lhs)
        except calc.CalcError:
            continue
        rhs = float(m.group("rhs").replace(",", ""))
        n += 1
        cands = [val] + ([val * 100] if m.group("pct") else [])
        dec = len(m.group("rhs").split(".")[1]) if "." in m.group("rhs") else 0
        tol = max(0.5 * 10 ** -dec, abs(rhs) * 0.005)
        if not any(abs(c - rhs) <= tol for c in cands):
            bad.append(f"{lhs} = {m.group('rhs')}{m.group('pct') or ''} (actual {calc.fmt(cands[-1])})")
    if not n:
        return []
    return [{"name": "arithmetic_correct", "passed": not bad, "measurable": True,
             "detail": f"{n} equation(s) recomputed" + (f"; wrong: {'; '.join(bad[:3])}" if bad else ", all correct")}]


def _variants(v: float) -> set[str]:
    out = {calc.fmt(v)}
    for d in (0, 1, 2):
        r = round(v, d)
        s = f"{r:.{d}f}"
        out.add(s)
        out.add(f"{r:,.{d}f}")
        if d and s.endswith("0"):
            out.add(s.rstrip("0").rstrip("."))
    return {s for s in out if s not in ("0", "-0")}


def check_calculations_used(calcs: list[dict], text: str) -> list[dict]:
    """The deliverable must report the calculator's authoritative values."""
    ok_calcs = [c for c in calcs if c.get("ok")]
    if not ok_calcs:
        return []
    plain = strip_code(text)
    nums = set(re.findall(r"-?\d[\d,]*(?:\.\d+)?", plain))
    used = [c for c in ok_calcs if _variants(c["value"]) & nums]
    missing = [f"{c['label'] or c['expression']} = {c['display']}" for c in ok_calcs if c not in used]
    passed = len(used) * 2 >= len(ok_calcs)
    return [{"name": "uses_computed_values", "passed": passed, "measurable": True,
             "detail": f"{len(used)}/{len(ok_calcs)} computed values reported" + (f"; missing: {'; '.join(missing[:3])}" if missing else "")}]


def number_in_text(value: float, text: str) -> bool:
    """True if `value` (in any reasonable rounding) is stated in the prose of `text`."""
    nums = set(re.findall(r"-?\d[\d,]*(?:\.\d+)?", strip_code(text)))
    return bool(_variants(value) & nums)
