"""Validate calculation formulas against the original question.

Two deterministic layers:
  1. Grounding: every operand must come from the question, a standard constant, or an earlier result.
  2. Reference formulas for recognised question shapes (series growth, per-month vs per-year pricing,
     "from A to B" percentage change). The agent's results must reproduce the reference values; the
     reference also records the assumption used when the wording is ambiguous.
"""
from __future__ import annotations

import re

from . import calc

CONSTANTS = {0, 1, 2, 4, 7, 10, 12, 24, 52, 60, 100, 365, 1000}
_PCT = re.compile(r"percent|percentage|%|growth rate|discount", re.I)
_LABELLED = re.compile(r"\b([A-Z][A-Za-z]{0,9}\s?\d{0,2})\s*[:=]\s*\$?\s*(\d[\d,]*(?:\.\d+)?)")
_MONTH = re.compile(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:dollars?\s*)?(?:per\s+month|/\s*month|a\s+month|monthly|/mo\b)", re.I)
_YEAR = re.compile(r"\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:dollars?\s*)?(?:per\s+year|/\s*year|a\s+year|annually|yearly|/yr\b)", re.I)


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def task_numbers(task: str) -> set[float]:
    """Numbers stated in the question (excluding label digits such as the 1 in Q1)."""
    text = re.sub(r"\b[A-Za-z]+\d+\b", " ", task)
    return {_num(n) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.011, abs(b) * 0.005)


def grounding_issues(calcs: list[dict], task: str) -> list[str]:
    base = task_numbers(task) | CONSTANTS
    # one level of derived intermediates (e.g. 12 x 12 = 144 written inline) is legitimate
    known = set(base) | {op(a, b) for a in base for b in base
                         for op in (lambda x, y: x * y, lambda x, y: x + y, lambda x, y: abs(x - y),
                                    lambda x, y: x / y if y else 0)}
    issues = []
    for c in calcs:
        if not c.get("ok"):
            continue
        expr = re.sub(r"\b[A-Za-z]+\d+\b", " ", c["expression"])
        for n in re.findall(r"\d[\d,]*(?:\.\d+)?", expr):
            v = _num(n)
            if not any(_close(v, k) for k in known):
                issues.append(f"'{c['expression']}' uses {n}, which is not in the question or an earlier result")
                break
        known.add(c["value"])
    return issues


def reference(task: str) -> list[dict]:
    """Deterministic reference calculations for recognised question shapes ([] if none apply)."""
    refs: list[dict] = []
    low = task.lower()
    # A) labelled series + "largest/smallest ... increase/decrease"
    series = [(lbl.strip(), _num(v)) for lbl, v in _LABELLED.findall(task)]
    if len(series) >= 3 and _PCT.search(task) and re.search(r"largest|biggest|highest|greatest|smallest|lowest", low):
        changes = [(series[i][0], series[i - 1][0], (series[i][1] - series[i - 1][1]) / series[i - 1][1] * 100,
                    f"({series[i][1]:g} - {series[i - 1][1]:g}) / {series[i - 1][1]:g} * 100")
                   for i in range(1, len(series)) if series[i - 1][1]]
        if changes:
            want_min = re.search(r"smallest|lowest|largest\s+(?:percentage\s+)?decrease|biggest\s+drop", low)
            best = (min if want_min else max)(changes, key=lambda c: c[2])
            refs.append({"label": f"{'smallest' if want_min else 'largest'} % change: {best[0]} vs {best[1]}",
                         "expression": best[3], "value": best[2], "answer_label": best[0],
                         "assumption": "percentage change of each period over the immediately previous period"})
            return refs
    # B) per-month vs per-year price
    m, y = _MONTH.search(task), _YEAR.search(task)
    if m and y and re.search(r"save|saving|cheaper|discount|difference|cost", low):
        mo, yr = _num(m.group(1)), _num(y.group(1))
        annualised = mo * 12
        refs.append({"label": "yearly saving (monthly price x 12 - yearly price)",
                     "expression": f"{mo:g} * 12 - {yr:g}", "value": annualised - yr,
                     "assumption": "monthly price annualised over 12 months"})
        if _PCT.search(task):
            base_year = re.search(r"relative to (?:paying )?(?:annual|yearly|the (?:annual|yearly))", low)
            base = yr if base_year else annualised
            refs.append({"label": f"percentage relative to {'the yearly price' if base_year else 'paying monthly for a year'}",
                         "expression": f"({mo:g} * 12 - {yr:g}) / {base:g} * 100", "value": (annualised - yr) / base * 100,
                         "assumption": "base = " + ("yearly price" if base_year else "12 monthly payments")})
        return refs
    # C) simple "from A to B" / "was A ... and B" percentage change with exactly two values
    nums = [n for n in re.findall(r"\d[\d,]*(?:\.\d+)?", re.sub(r"\b[A-Za-z]+\d+\b", " ", task))]
    if len(nums) == 2 and re.search(r"percent(?:age)?\s+(?:increase|decrease|change|growth)|grew|growth rate", low):
        a, b = _num(nums[0]), _num(nums[1])
        if a:
            refs.append({"label": "percentage change from the first to the second value",
                         "expression": f"({b:g} - {a:g}) / {a:g} * 100", "value": (b - a) / a * 100,
                         "assumption": "base = the earlier (first) value"})
    return refs


def mismatches(calcs: list[dict], refs: list[dict]) -> list[str]:
    values = [c["value"] for c in calcs if c.get("ok")]
    return [f"the question requires {r['label']}: {r['expression']} = {calc.fmt(r['value'])}, "
            "but no submitted formula produces that value" for r in refs
            if not any(_close(v, r["value"]) for v in values)]


def validate(calcs: list[dict], task: str) -> dict:
    refs = reference(task)
    return {"reference": refs, "grounding": grounding_issues(calcs, task), "mismatch": mismatches(calcs, refs)}
