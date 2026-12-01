"""OpenPoke's own suggested fix for agent overload, kept as a baseline: semantic search over agent descriptions.

With `OPENPOKE_LEGACY_ROSTER_TOP_K` set (legacy mode only), the coordinator is shown only the k agents whose
descriptions are most similar to the message it is answering, instead of the whole roster. An agent's description
is its name and the first request it was given. Embeddings come from OpenRouter and are cached per text, so each
description is embedded once. If the embedding call fails, the full roster is shown, as upstream would.
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List, Sequence

import httpx

from ...config import get_settings
from ...logging_config import logger

MODEL = "openai/text-embedding-3-small"
_URL = "https://openrouter.ai/api/v1/embeddings"
_cache: Dict[str, List[float]] = {}
failures = 0  # embedding calls that failed (the full roster was shown instead)


def _embed(texts: Sequence[str]) -> None:
    todo = [t for t in dict.fromkeys(texts) if t not in _cache]
    headers = {"Authorization": f"Bearer {get_settings().openrouter_api_key or ''}"}
    with httpx.Client(timeout=60) as client:
        for i in range(0, len(todo), 256):
            batch = todo[i:i + 256]
            resp = client.post(_URL, headers=headers, json={"model": MODEL, "input": batch})
            resp.raise_for_status()
            for text, item in zip(batch, resp.json()["data"]):
                _cache[text] = item["embedding"]


def _cosine(a: List[float], b: List[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def top_k(query: str, names: Sequence[str], k: int, describe: Callable[[str], str]) -> List[str]:
    """The k agent names whose descriptions are closest to the query, most similar first."""

    global failures
    descriptions = {name: describe(name) for name in names}
    try:
        _embed([query, *descriptions.values()])
    except Exception as exc:  # pragma: no cover - network
        failures += 1
        logger.warning("roster search failed; showing the full roster", extra={"error": str(exc)})
        return list(names)
    q = _cache[query]
    ranked = sorted(names, key=lambda n: _cosine(q, _cache[descriptions[n]]), reverse=True)
    return ranked[:k]


__all__ = ["MODEL", "top_k"]
