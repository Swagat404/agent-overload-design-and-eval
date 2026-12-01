"""The benchmark's model client: the same request as the server's, with prompt caching and cost reporting.

Eval-only. It sends exactly the same text; it only marks the repeated prefix so the provider can bill
it at the cached rate, and asks for the real cost of each call. Every system under test uses it.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import httpx

from server.config import get_settings
from server.openrouter_client.client import OpenRouterError

_CACHE = {"type": "ephemeral"}
_SUMMARY_END = "</conversation_summary>"


def _marked(messages: List[Dict[str, Any]], system: Optional[str]) -> List[Dict[str, Any]]:
    """At most 4 cache marks: system prompt, end of the chat summary, end of the first message, latest message."""

    out, marks = [], 4
    if system:
        out.append({"role": "system", "content": [{"type": "text", "text": system, "cache_control": _CACHE}]})
        marks -= 1
    msgs = [dict(m) for m in messages]
    first = next((m for m in msgs if m.get("role") == "user" and isinstance(m.get("content"), str)), None)
    if first is not None:
        text, parts = first["content"], []
        cut = text.find(_SUMMARY_END)
        if cut > 0:
            cut += len(_SUMMARY_END)
            parts.append({"type": "text", "text": text[:cut], "cache_control": _CACHE})
            text, marks = text[cut:], marks - 1
        parts.append({"type": "text", "text": text, "cache_control": _CACHE})
        first["content"], marks = parts, marks - 1
    last = msgs[-1] if msgs else None
    if last is not None and last is not first and marks > 0 and last.get("role") == "user" and isinstance(last.get("content"), str):
        last["content"] = [{"type": "text", "text": last["content"], "cache_control": _CACHE}]
    return out + msgs


async def request(*, model: str, messages: List[Dict[str, Any]], system: Optional[str] = None,
                  api_key: Optional[str] = None, tools: Optional[List[Dict[str, Any]]] = None,
                  temperature: Optional[float] = None, **_) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"model": model, "messages": _marked(messages, system), "stream": False,
                               "usage": {"include": True}}
    if temperature is not None:  # the judge; the systems under test keep the server's default
        payload["temperature"] = temperature
    if tools:
        payload["tools"] = tools
    key = api_key or get_settings().openrouter_api_key
    async with httpx.AsyncClient() as client:
        try:
            resp = await client.post("https://openrouter.ai/api/v1/chat/completions", json=payload, timeout=60.0,
                                     headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        except httpx.HTTPError as exc:
            raise OpenRouterError(f"OpenRouter request failed: {exc}") from exc
    if resp.status_code >= 400:
        raise OpenRouterError(f"OpenRouter request failed ({resp.status_code}): {resp.text[:300]}")
    return resp.json()
