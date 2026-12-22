"""Minimal streaming client for the local Ollama server (no extra SDK dependency)."""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

import httpx

from . import config


class LLMError(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


def list_models() -> list[dict[str, Any]]:
    """Locally installed Ollama models (never pulls anything)."""
    r = httpx.get(f"{config.OLLAMA_URL}/api/tags", timeout=5)
    r.raise_for_status()
    return r.json().get("models", [])


def chat_models() -> list[str]:
    """Installed models usable for chat (embedding-only models excluded)."""
    out = []
    for m in list_models():
        fams = (m.get("details") or {}).get("families") or []
        name = m.get("name", "")
        if "embed" in name.lower() or any("bert" in f.lower() for f in fams):
            continue
        out.append(name)
    return out


def chat(
    *,
    model: str,
    system: str,
    user: str,
    schema: dict | None = None,
    temperature: float = 0.3,
    on_delta: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
    timeout_s: float = config.LLM_CALL_TIMEOUT_S,
    stats: dict | None = None,
) -> str:
    """Stream one chat completion from Ollama and return the full text.
    If `stats` is given it is filled with latency_ms, ttft_ms, prompt_tokens, completion_tokens."""
    payload: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "stream": True,
        "keep_alive": config.KEEP_ALIVE,
        "options": {
            "temperature": temperature,
            "num_ctx": config.NUM_CTX,
            "num_predict": config.NUM_PREDICT,
        },
    }
    if schema is not None:
        payload["format"] = schema
    t0 = time.monotonic()
    deadline = t0 + timeout_s
    parts: list[str] = []
    st = stats if stats is not None else {}
    try:
        with httpx.Client(timeout=httpx.Timeout(timeout_s, connect=5)) as client:
            with client.stream("POST", f"{config.OLLAMA_URL}/api/chat", json=payload) as resp:
                if resp.status_code != 200:
                    body = resp.read().decode(errors="replace")[:300]
                    raise LLMError(f"Ollama HTTP {resp.status_code}: {body}")
                for line in resp.iter_lines():
                    if cancel is not None and cancel.is_set():
                        raise Cancelled("cancelled")
                    if time.monotonic() > deadline:
                        raise LLMError(f"LLM call exceeded {timeout_s}s")
                    if not line:
                        continue
                    obj = json.loads(line)
                    if obj.get("error"):
                        raise LLMError(f"Ollama error: {obj['error']}")
                    piece = (obj.get("message") or {}).get("content", "")
                    if piece:
                        if not parts:
                            st["ttft_ms"] = int((time.monotonic() - t0) * 1000)
                        parts.append(piece)
                        if on_delta:
                            on_delta(piece)
                    if obj.get("done"):
                        st["prompt_tokens"] = obj.get("prompt_eval_count")
                        st["completion_tokens"] = obj.get("eval_count")
                        break
    except httpx.HTTPError as e:
        raise LLMError(f"Ollama request failed: {e}") from e
    finally:
        st["latency_ms"] = int((time.monotonic() - t0) * 1000)
    return "".join(parts)


def chat_json(
    *,
    schema: dict,
    retries: int = config.MAX_LLM_RETRIES,
    on_attempt: Callable[[int, str | None], None] | None = None,
    validate: Callable[[dict], None] | None = None,
    on_call: Callable[[int, dict, str | None], None] | None = None,
    **kwargs: Any,
) -> dict:
    """Structured output: Ollama constrains output to `schema`; we still validate and retry (bounded)."""
    required = schema.get("required", [])
    last_err: str | None = None
    user = kwargs.pop("user")
    for attempt in range(retries + 1):
        if on_attempt:
            on_attempt(attempt, last_err)
        prompt = user if attempt == 0 else (
            f"{user}\n\nYour previous answer was invalid ({last_err}). "
            "Reply with ONLY a valid JSON object matching the schema."
        )
        stats: dict = {}
        err: str | None = None
        try:
            text = chat(schema=schema, user=prompt, stats=stats, **kwargs)
            data = json.loads(text)
            if not isinstance(data, dict):
                raise ValueError("top-level JSON is not an object")
            missing = [k for k in required if k not in data]
            if missing:
                raise ValueError(f"missing keys {missing}")
            if validate:
                validate(data)  # raises ValueError with a reason the model sees on retry
            return data
        except Cancelled:
            err = "cancelled"
            raise
        except (LLMError, ValueError) as e:  # json.JSONDecodeError is a ValueError
            last_err = err = str(e)[:200]
        finally:
            if on_call:
                on_call(attempt, stats, err)
    raise LLMError(f"No valid structured output after {retries + 1} attempts: {last_err}")
