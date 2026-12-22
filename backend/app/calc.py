"""Restricted calculator: arithmetic only, evaluated from a whitelisted AST (never exec/eval).

It has no side effects and no access to names other than a few math functions/constants,
so it runs in-process without the code sandbox or human approval.
"""
from __future__ import annotations

import ast
import math
import operator
import re

MAX_EXPR_CHARS = 300
MAX_NODES = 120
MAX_MAGNITUDE = 1e15
MAX_EXPONENT = 64

_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCS = {"sqrt": math.sqrt, "log": math.log, "log10": math.log10, "exp": math.exp, "abs": abs,
          "round": round, "min": min, "max": max, "floor": math.floor, "ceil": math.ceil}
_CONSTS = {"pi": math.pi, "e": math.e}


class CalcError(ValueError):
    pass


def normalise(expr: str) -> str:
    """Accept common written forms: 1,200  12×3  10÷4  2^8  $120  15%."""
    s = expr.strip().replace("×", "*").replace("÷", "/").replace("−", "-").replace("^", "**")
    s = re.sub(r"(?<=\d),(?=\d{3}\b)", "", s)          # thousands separators
    s = s.replace("$", "").replace("€", "").replace("£", "")
    s = re.sub(r"(?<=[\d)])\s*[xX]\s*(?=[\d(])", "*", s)  # 3 x 4
    s = re.sub(r"(\d+(?:\.\d+)?)\s*%", r"(\1/100)", s)    # 15% -> 0.15
    return s


def evaluate(expr: str) -> float:
    if not expr or len(expr) > MAX_EXPR_CHARS:
        raise CalcError(f"expression must be 1-{MAX_EXPR_CHARS} characters")
    try:
        tree = ast.parse(normalise(expr), mode="eval")
    except SyntaxError as e:
        raise CalcError(f"not a valid arithmetic expression: {e.msg}") from e
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise CalcError("expression too complex")

    def ev(n: ast.AST) -> float:
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.Name) and n.id in _CONSTS:
            return _CONSTS[n.id]
        if isinstance(n, ast.UnaryOp) and type(n.op) in _UNARY:
            return _UNARY[type(n.op)](ev(n.operand))
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and (abs(b) > MAX_EXPONENT or abs(a) > 1e6):
                raise CalcError("exponent too large")
            try:
                r = _BIN[type(n.op)](a, b)
            except ZeroDivisionError as e:
                raise CalcError("division by zero") from e
            if isinstance(r, complex) or abs(r) > MAX_MAGNITUDE:
                raise CalcError("result out of range")
            return r
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in _FUNCS
                and not n.keywords and len(n.args) <= 10):
            try:
                return _FUNCS[n.func.id](*[ev(a) for a in n.args])
            except (ValueError, TypeError, OverflowError) as e:
                raise CalcError(f"{n.func.id}: {e}") from e
        raise CalcError(f"unsupported element: {type(n).__name__}")

    r = ev(tree)
    if isinstance(r, float) and (math.isnan(r) or math.isinf(r)):
        raise CalcError("result is not a finite number")
    return r


def fmt(v: float) -> str:
    if float(v).is_integer():
        return str(int(v))
    return f"{v:.4f}".rstrip("0").rstrip(".")


def run_calculations(items: list[dict], limit: int = 12) -> list[dict]:
    out = []
    for it in (items or [])[:limit]:
        label, expr = str(it.get("label", "")).strip()[:120], str(it.get("expression", "")).strip()
        try:
            v = evaluate(expr)
            out.append({"label": label, "expression": expr, "value": v, "display": fmt(v), "ok": True})
        except CalcError as e:
            out.append({"label": label, "expression": expr, "error": str(e), "ok": False})
    return out
