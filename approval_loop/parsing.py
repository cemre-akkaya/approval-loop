"""Multi-tier JSON extraction from LLM replies.

Models intermittently prepend prose ("Here are the proposals:") or wrap the
JSON in code fences despite explicit instruction. One-tier parsing silently
drops entire runs — and the loss is invisible, because the run still
"succeeds" with zero proposals. So we parse in three escalating passes.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

_FENCE_RE = re.compile(r"```(?:json|JSON)?\s*\n(.*?)```", re.DOTALL)


def multi_tier_json_parse(text: str) -> list[dict[str, Any]]:
    """Extract a list of JSON objects from an LLM reply.

    Tier 1: the whole string is JSON.
    Tier 2: the first fenced code block is JSON.
    Tier 3: the slice from the first '[' to the last ']' is JSON.

    A single object is normalized to a one-element list. On total failure the
    first ~500 chars are logged and [] is returned — the caller counts drops.
    """
    if not text or not text.strip():
        return []

    candidates = [text.strip()]
    fence = _FENCE_RE.search(text)
    if fence:
        candidates.append(fence.group(1).strip())
    start, end = text.find("["), text.rfind("]")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])

    for candidate in candidates:
        parsed = _try_parse(candidate)
        if parsed is not None:
            return parsed

    logger.warning("multi_tier_json_parse: all tiers failed; head=%r", text[:500])
    return []


def _try_parse(candidate: str) -> list[dict[str, Any]] | None:
    try:
        value = json.loads(candidate)
    except (json.JSONDecodeError, ValueError):
        return None
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        # Tier 3 can capture a bracket inside a string and "succeed" on
        # something that is not a proposal list. Only accept lists of objects.
        if all(isinstance(item, dict) for item in value):
            return value
        return None
    return None
