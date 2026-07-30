"""Finding normalization: two failure classes, two channels — never one list.

Observers append their own failures to the findings list ("upstream request
timed out"). Those then render as business findings, and the reviewer
concludes the system under management is broken rather than the scanner.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

_INFRA_PATTERNS = [
    r"\btime[d]?\s*out\b",
    r"\bconnection (reset|refused|aborted|error)\b",
    r"\b(50[0234]|429)\b.*\b(error|status|response)\b",
    r"\brate limit",
    r"\bssl\b.*\b(error|verification)\b",
    r"\bdns\b.*\bresolution\b",
    r"\btraceback \(most recent call last\)",
    r"\b(read|write) operation timed out\b",
    r"\bupstream\b.*\b(unavailable|error|failed)\b",
]
_INFRA_RE = re.compile("|".join(_INFRA_PATTERNS), re.IGNORECASE)

# Canonical resource identity: observers name the same thing many ways.
_ID_KEYS = ("resource_id", "item_id", "shelf_id", "record_id", "entity_id", "id", "handle")
_TYPE_HINTS = {
    "item_id": "item",
    "shelf_id": "shelf",
    "record_id": "record",
    "entity_id": "entity",
    "handle": "item",
}


def is_infrastructure_error(finding: dict[str, Any] | str) -> bool:
    text = finding if isinstance(finding, str) else str(finding.get("finding", "")) + " " + str(
        finding.get("detail", "")
    )
    return bool(_INFRA_RE.search(text))


@dataclass
class NormalizedFindings:
    findings: list[dict[str, Any]]
    dropped_count: int = 0
    dropped: list[dict[str, Any]] = field(default_factory=list)


def normalize_findings(findings: list[dict[str, Any] | str]) -> NormalizedFindings:
    """Drop infrastructure errors, canonicalize resource identity.

    The dropped count comes back separately so the caller can surface
    "the observer hit N internal errors this run" as a banner instead of
    letting scanner failures masquerade as business findings.
    """
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    for raw in findings:
        entry = {"finding": raw} if isinstance(raw, str) else dict(raw)
        if is_infrastructure_error(entry):
            dropped.append(entry)
            continue
        kept.append(_canonicalize(entry))
    return NormalizedFindings(findings=kept, dropped_count=len(dropped), dropped=dropped)


def _canonicalize(entry: dict[str, Any]) -> dict[str, Any]:
    if "resource_id" in entry:
        return entry
    for key in _ID_KEYS:
        if key in entry and key != "resource_id":
            entry["resource_id"] = entry.pop(key)
            entry.setdefault("resource_type", _TYPE_HINTS.get(key, "unknown"))
            break
    return entry
