"""Safe, restricted tools. Each one only runs after explicit human approval (see graph.approval_node)."""
from __future__ import annotations

import ast
from urllib.parse import quote

import httpx

import re


from . import config, isolation, security

ALLOWED_IMPORTS = {
    "math", "statistics", "json", "re", "itertools", "collections", "functools", "datetime",
    "random", "string", "fractions", "decimal", "heapq", "bisect", "textwrap", "operator",
    "dataclasses", "typing", "enum", "time", "calendar",
}
FORBIDDEN_NAMES = {
    "open", "exec", "eval", "compile", "__import__", "input", "globals", "locals", "vars",
    "getattr", "setattr", "delattr", "breakpoint", "help", "exit", "quit", "memoryview",
    "__builtins__", "__loader__", "__spec__",
}
MAX_CODE_CHARS = 8000


class ToolRejected(ValueError):
    pass


def validate_python(code: str) -> None:
    """Static policy check. Raises ToolRejected with the reason."""
    if len(code) > MAX_CODE_CHARS:
        raise ToolRejected(f"code longer than {MAX_CODE_CHARS} characters")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ToolRejected(f"syntax error: {e}") from e
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    raise ToolRejected(f"import of '{a.name}' is not allowed")
        elif isinstance(node, ast.ImportFrom):
            if node.level or (node.module or "").split(".")[0] not in ALLOWED_IMPORTS:
                raise ToolRejected(f"import from '{node.module}' is not allowed")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            raise ToolRejected(f"use of '{node.id}' is not allowed")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ToolRejected(f"access to private attribute '{node.attr}' is not allowed")
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            raise ToolRejected("global/nonlocal statements are not allowed")


class ExecutionUnavailable(ToolRejected):
    pass


def code_execution_status() -> dict:
    return dict(isolation.STATUS)


def run_python(code: str, timeout_s: float | None = None) -> dict:
    """Execute validated Python inside the OS-level sandbox (AppContainer + Job Object).
    Refuses to run if the sandbox self-test did not verify isolation."""
    validate_python(code)
    if not isolation.STATUS.get("available"):
        raise ExecutionUnavailable(f"code execution disabled: {isolation.STATUS.get('reason')}")
    return isolation.run_isolated(code, mode="exec", timeout_s=timeout_s,
                                  allowed_imports=",".join(sorted(ALLOWED_IMPORTS)))


WIKI_HOST = "https://en.wikipedia.org"
_UA = {"User-Agent": "AgentFlowAI/0.1 (local research tool)"}


def _ddg_target(href: str) -> str:
    """DuckDuckGo wraps result links as //duckduckgo.com/l/?uddg=<url>."""
    from urllib.parse import parse_qs, unquote, urlsplit
    if href.startswith("//"):
        href = "https:" + href
    p = urlsplit(href)
    if p.hostname and p.hostname.endswith("duckduckgo.com") and p.path.startswith("/l/"):
        return unquote(parse_qs(p.query).get("uddg", [""])[0])
    return href


def _snippet_on_page(snippet: str, page: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9]{4,}", snippet.lower())]
    if not words:
        return False
    low = page.lower()
    return sum(w in low for w in words) / len(words) >= 0.5


def _fetch_source(i: int, url: str, title: str, snippet: str) -> dict:
    src = {"id": i, "title": title[:200], "url": url, "domain": urlsplit_host(url), "snippet": snippet[:400],
           "fetched": False, "verified": False, "injection_flags": [], "text": "", "excerpt": ""}
    try:
        security.check_url(url)
        r = security.safe_get(url, timeout=8)
        if r.status_code != 200:
            src["error"] = f"HTTP {r.status_code}"
            return src
        page_title, text = security.html_to_text(r.text)
        clean, flags = security.neutralise(text)
        src.update(fetched=True, title=(page_title or title)[:200], injection_flags=flags,
                   verified=_snippet_on_page(snippet, text), text=clean[:8000], excerpt=clean[:1200])
    except (security.UnsafeURL, httpx.HTTPError) as e:
        src["error"] = str(e)[:200]
    return src


def urlsplit_host(url: str) -> str:
    from urllib.parse import urlsplit
    return (urlsplit(url).hostname or "").lower()


def web_search(query: str) -> dict:
    """Authorized web search: DuckDuckGo HTML results, top pages fetched through the SSRF-safe client,
    page text neutralised against prompt injection, and each search snippet verified against the page."""
    from concurrent.futures import ThreadPoolExecutor
    from html import unescape
    query = re.sub(r"\s+", " ", query).strip()[:200]
    if not query:
        raise ToolRejected("empty query")
    r = security.safe_get(config.WEB_SEARCH_URL, data={"q": query}, timeout=12)
    html = r.text
    links = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S)
    snippets = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', html, re.S)
    results, seen = [], set()
    for k, (href, title) in enumerate(links):
        url = _ddg_target(unescape(href))
        if not url or url in seen or "duckduckgo.com" in url:
            continue
        seen.add(url)
        strip = lambda h: re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", h))).strip()
        results.append((url, strip(title), strip(snippets[k]) if k < len(snippets) else ""))
        if len(results) >= config.WEB_MAX_RESULTS:
            break
    rejected = []
    safe = []
    for url, title, snip in results:
        try:
            security.check_url(url, resolve=False)
            safe.append((url, title, snip))
        except security.UnsafeURL as e:
            rejected.append({"url": url[:200], "reason": str(e)})
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_fetch_source, i + 1, u, t, s) for i, (u, t, s) in enumerate(safe[: config.WEB_FETCH_PAGES])]
        sources = [f.result() for f in futs]
    return {"ok": bool(sources), "query": query, "engine": "duckduckgo", "sources": sources, "rejected_urls": rejected}


def wikipedia_lookup(query: str) -> dict:
    """Read-only lookup restricted to the English Wikipedia API."""
    query = query.strip()[:200]
    if not query:
        raise ToolRejected("empty query")
    with httpx.Client(timeout=10, headers=_UA, follow_redirects=False) as c:
        r = c.get(f"{WIKI_HOST}/w/api.php", params={
            "action": "query", "list": "search", "srsearch": query, "srlimit": 3,
            "format": "json", "formatversion": 2,
        })
        r.raise_for_status()
        hits = r.json().get("query", {}).get("search", [])
        if not hits:
            return {"ok": True, "query": query, "pages": []}
        pages = []
        for h in hits[:2]:
            s = c.get(f"{WIKI_HOST}/api/rest_v1/page/summary/{quote(h['title'].replace(' ', '_'))}")
            if s.status_code != 200:
                continue
            j = s.json()
            pages.append({
                "title": j.get("title", h["title"]),
                "extract": (j.get("extract") or "")[:1500],
                "url": ((j.get("content_urls") or {}).get("desktop") or {}).get("page", ""),
            })
    return {"ok": True, "query": query, "pages": pages}


TOOLS = {
    "run_python": {"label": "Execute Python code (OS-isolated sandbox)", "external": False},
    "wikipedia": {"label": "Search Wikipedia (external network request)", "external": True},
    "web_search": {"label": "Web search + fetch top pages (external network request)", "external": True},
    "calculator": {"label": "Restricted arithmetic calculator (no approval needed)", "external": False},
}


def execute_tool(tool: str, payload: dict) -> dict:
    if tool == "run_python":
        code, tests = payload.get("code", ""), (payload.get("tests") or "").strip()
        if not tests:
            return run_python(code)
        marker = "__AGENTFLOW_TESTS_PASSED__"
        out = run_python(f"{code}\n\n# --- agent-written tests ---\n{tests}\nprint({marker!r})")
        out["tests_run"] = True
        out["tests_passed"] = bool(out["ok"] and marker in out["stdout"])
        out["stdout"] = out["stdout"].replace(marker, "").rstrip()
        return out
    if tool == "wikipedia":
        return wikipedia_lookup(payload.get("query", ""))
    if tool == "web_search":
        return web_search(payload.get("query", ""))
    raise ToolRejected(f"unknown tool '{tool}'")
