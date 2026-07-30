"""Vocabulary and parameter validation for parsed proposals.

Type-correct and param-correct are different failures and are counted
differently: a wrong action type means the model invented vocabulary, a
param mismatch means it knew the verb but got the nouns wrong. The fix for
the first lives in the vocabulary block; the fix for the second lives in the
few-shot examples. Collapsing them into one counter hides which one you have.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .registry import ActionRegistry


@dataclass
class ValidationResult:
    ok: bool
    violations: list[str] = field(default_factory=list)


def validate_vocabulary(raw: dict[str, Any], registry: ActionRegistry) -> ValidationResult:
    """Every action's type must be a key in the registry.

    Models invent plausible-sounding siblings — given `attach_item_to_shelf`
    they will produce `merge_shelves`. Without this gate those proposals reach
    the queue, a human approves them, the dispatcher finds no handler, and the
    UI shows green while nothing happened. Silent no-op on approval is the
    worst bug this library exists to prevent.
    """
    actions = raw.get("actions")
    if not isinstance(actions, list) or len(actions) == 0:
        return ValidationResult(False, ["proposal has no actions"])
    violations = []
    for i, action in enumerate(actions):
        if not isinstance(action, dict) or "type" not in action:
            violations.append(f"action[{i}] missing 'type'")
            continue
        if action["type"] not in registry:
            violations.append(f"action[{i}] unknown action type '{action['type']}'")
    return ValidationResult(not violations, violations)


def validate_params(raw: dict[str, Any], registry: ActionRegistry) -> ValidationResult:
    """Run each action's params through its registered ParamSchema.

    Assumes vocabulary validation already passed; unknown types are skipped
    here so the two failure classes never blur together.
    """
    violations = []
    for i, action in enumerate(raw.get("actions", [])):
        if not isinstance(action, dict):
            continue
        registered = registry.get(action.get("type", ""))
        if registered is None:
            continue
        ok, violation = registered.params.validate(action.get("params", {}) or {})
        if not ok:
            violations.append(f"action[{i}] ({action['type']}): {violation}")
    return ValidationResult(not violations, violations)
