"""Provider-agnostic LLM access (B3).

Roles: "tutor", "extractor", "facilitator". Provider chosen by settings.llm_provider;
each role maps to a model per provider. Phase 0 uses sync calls (CLI workers).
"""
import json
import time

import httpx

from app.core.config import get_settings

RETRYABLE = {429, 500, 502, 503, 529}


def _role_model(role: str) -> str:
    s = get_settings()
    if s.llm_provider == "claude":
        return {
            "tutor": s.claude_tutor_model,
            "facilitator": s.claude_tutor_model,
            "extractor": s.claude_extractor_model,
        }[role]
    return {
        "tutor": s.ollama_tutor_model,
        "facilitator": s.ollama_tutor_model,
        "extractor": s.ollama_extractor_model,
    }[role]


def complete(role: str, system: str, messages: list[dict], json_mode: bool = False,
             max_tokens: int = 1024) -> str:
    """messages: [{"role": "user"|"assistant", "content": str}] -> assistant text."""
    s = get_settings()
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            if s.llm_provider == "claude":
                return _claude(role, system, messages, max_tokens)
            return _ollama(role, system, messages, json_mode, max_tokens)
        except httpx.HTTPStatusError as e:
            last_err = e
            if e.response.status_code not in RETRYABLE:
                raise
        except httpx.TransportError as e:
            last_err = e
        time.sleep(2**attempt)
    raise RuntimeError(f"LLM call failed after retries: {last_err}")


def _ollama(role: str, system: str, messages: list[dict], json_mode: bool,
            max_tokens: int) -> str:
    s = get_settings()
    payload = {
        "model": _role_model(role),
        "messages": [{"role": "system", "content": system}, *messages],
        "stream": False,
        "options": {"num_predict": max_tokens, "temperature": 0.2 if json_mode else 0.7},
    }
    if json_mode:
        payload["format"] = "json"
    r = httpx.post(f"{s.ollama_url}/api/chat", json=payload, timeout=180)
    r.raise_for_status()
    return r.json()["message"]["content"]


def _claude(role: str, system: str, messages: list[dict], max_tokens: int) -> str:
    s = get_settings()
    r = httpx.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": s.anthropic_api_key, "anthropic-version": "2023-06-01"},
        json={
            "model": _role_model(role),
            "system": system,
            "messages": messages,
            "max_tokens": max_tokens,
        },
        timeout=180,
    )
    r.raise_for_status()
    return "".join(b["text"] for b in r.json()["content"] if b["type"] == "text")


def stream(role: str, system: str, messages: list[dict], max_tokens: int = 2048):
    """Yield text deltas. Sync generator (served via StreamingResponse threadpool)."""
    s = get_settings()
    if s.llm_provider == "claude":
        yield from _claude_stream(role, system, messages, max_tokens)
    else:
        yield from _ollama_stream(role, system, messages, max_tokens)


def _ollama_stream(role: str, system: str, messages: list[dict], max_tokens: int):
    s = get_settings()
    with httpx.stream(
        "POST",
        f"{s.ollama_url}/api/chat",
        json={
            "model": _role_model(role),
            "messages": [{"role": "system", "content": system}, *messages],
            "stream": True,
            "options": {"num_predict": max_tokens},
        },
        timeout=300,
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line:
                continue
            chunk = json.loads(line)
            delta = chunk.get("message", {}).get("content", "")
            if delta:
                yield delta
            if chunk.get("done"):
                return


def _claude_stream(role: str, system: str, messages: list[dict], max_tokens: int):
    s = get_settings()
    with httpx.stream(
        "POST",
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": s.anthropic_api_key, "anthropic-version": "2023-06-01"},
        json={
            "model": _role_model(role),
            "system": system,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": True,
        },
        timeout=300,
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload == "[DONE]":
                return
            event = json.loads(payload)
            if event.get("type") == "content_block_delta":
                delta = event.get("delta", {}).get("text", "")
                if delta:
                    yield delta


def complete_json(role: str, system: str, messages: list[dict],
                  max_tokens: int = 1024) -> dict | None:
    """JSON-contract completion with one repair retry. Returns None on failure."""
    raw = complete(role, system, messages, json_mode=True, max_tokens=max_tokens)
    for _ in range(2):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            raw = complete(
                role,
                "Return ONLY valid JSON. No prose, no markdown fences.",
                [{"role": "user", "content": f"Fix this into valid JSON:\n{raw}"}],
                json_mode=True,
                max_tokens=max_tokens,
            )
    return None
