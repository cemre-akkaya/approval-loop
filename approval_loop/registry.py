"""Action registry: the single source of truth for what the agent may propose.

The LLM's action vocabulary is rendered *from this registry* at prompt-build
time. There is deliberately no other enumeration of action types anywhere in
this library — a second list is how vocabulary drift starts.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any


class RegistryError(Exception):
    pass


@dataclass(frozen=True)
class ParamSchema:
    required: list[str] = field(default_factory=list)
    # each inner list is an alternative; all keys of at least one alternative must be present
    one_of: list[list[str]] = field(default_factory=list)
    types: dict[str, type | tuple[type, ...]] = field(default_factory=dict)
    optional: list[str] = field(default_factory=list)

    def validate(self, params: dict[str, Any]) -> tuple[bool, str | None]:
        """Return (ok, violation). Never raises."""
        if not isinstance(params, dict):
            return False, f"params must be an object, got {type(params).__name__}"
        missing = [k for k in self.required if k not in params]
        if missing:
            return False, f"missing required key {missing}"
        if self.one_of:
            satisfied = any(all(k in params for k in alt) for alt in self.one_of)
            if not satisfied:
                alts = " OR ".join(str(alt) for alt in self.one_of)
                return False, f"none of the alternative key sets present: {alts}"
        for key, expected in self.types.items():
            if key in params and params[key] is not None:
                value = params[key]
                # bool is an int subclass; treat it as its own type
                if isinstance(value, bool) and (
                    expected is not bool
                    and not (isinstance(expected, tuple) and bool in expected)
                ):
                    return False, f"param '{key}' must be {_type_name(expected)}, got bool"
                if not isinstance(value, expected):
                    return (
                        False,
                        (
                            f"param '{key}' must be {_type_name(expected)}, "
                            f"got {type(value).__name__}"
                        ),
                    )
        return True, None

    def describe(self) -> str:
        """One-sentence constraint summary, rendered into the prompt."""
        parts: list[str] = []
        if self.required:
            parts.append(f"required keys: {', '.join(self.required)}")
        if self.one_of:
            alts = " or ".join("(" + ", ".join(alt) + ")" for alt in self.one_of)
            parts.append(f"must include one of: {alts}")
        if self.optional:
            parts.append(f"optional keys: {', '.join(self.optional)}")
        return "; ".join(parts) if parts else "no required keys"


def _type_name(t: type | tuple[type, ...]) -> str:
    if isinstance(t, tuple):
        return "|".join(x.__name__ for x in t)
    return t.__name__


@dataclass
class Context:
    """Carrier for whatever your handlers need (API clients, config).

    The library never inspects the contents; it just passes this through.
    """

    client: Any = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ActionResult:
    """before_state is the undo tape: capture what the inverse needs, JSON-serializable only."""

    before_state: dict[str, Any]
    after_state: dict[str, Any]


Handler = Callable[[dict[str, Any], Context], ActionResult]
Inverse = Callable[[dict[str, Any], dict[str, Any], Context], None]


@dataclass
class RegisteredAction:
    type: str
    description: str
    params: ParamSchema
    handler: Handler
    example: dict[str, Any] | None = None
    reversible: bool = False
    approval_target: str = "default"
    notes: list[str] = field(default_factory=list)
    inverse: Inverse | None = None
    undo_window: timedelta | None = timedelta(days=7)


class ActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[str, RegisteredAction] = {}

    def register(
        self,
        action_type: str,
        *,
        description: str,
        params: ParamSchema | None = None,
        example: dict[str, Any] | None = None,
        reversible: bool = False,
        approval_target: str = "default",
        notes: list[str] | None = None,
        undo_window: timedelta | None = timedelta(days=7),
    ) -> Callable[[Handler], Handler]:
        if action_type in self._actions:
            raise RegistryError(f"action type '{action_type}' registered twice")

        def decorator(fn: Handler) -> Handler:
            self._actions[action_type] = RegisteredAction(
                type=action_type,
                description=description,
                params=params or ParamSchema(),
                handler=fn,
                example=example,
                reversible=reversible,
                approval_target=approval_target,
                notes=list(notes or []),
                undo_window=undo_window,
            )
            return fn

        return decorator

    def inverse(self, action_type: str) -> Callable[[Inverse], Inverse]:
        def decorator(fn: Inverse) -> Inverse:
            action = self._actions.get(action_type)
            if action is None:
                raise RegistryError(
                    f"cannot register inverse for unknown action '{action_type}'"
                )
            action.inverse = fn
            return fn

        return decorator

    def get(self, action_type: str) -> RegisteredAction | None:
        return self._actions.get(action_type)

    def types(self) -> set[str]:
        return set(self._actions)

    def __contains__(self, action_type: str) -> bool:
        return action_type in self._actions

    def __iter__(self):
        return iter(self._actions.values())

    def __len__(self) -> int:
        return len(self._actions)

    def validate(self) -> None:
        """Fail at startup, not at 3 a.m. when someone clicks Undo."""
        problems = [
            f"'{a.type}' declares reversible=True but has no registered inverse"
            for a in self._actions.values()
            if a.reversible and a.inverse is None
        ]
        if problems:
            raise RegistryError("; ".join(problems))

    # ---- prompt rendering ------------------------------------------------

    def render_prompt_section(self) -> str:
        """The LLM's vocabulary, generated from the handlers themselves.

        If a handler is deleted it vanishes from the prompt in the same
        commit; the model structurally cannot learn about an action the
        code cannot run.
        """
        if not self._actions:
            return "No actions are currently available. Propose nothing."
        lines = ["## Available actions", ""]
        for a in self._actions.values():
            sig = ", ".join(
                f"{k}: {_type_name(a.params.types[k])}" if k in a.params.types else k
                for k in (a.params.required or a.params.optional or [])
            )
            lines.append(f"- {a.type}({sig}): {a.description}")
        lines += [
            "",
            "## Exact parameter shapes",
            "",
            (
                "Proposals whose actions do not match these shapes are dropped by a "
                "validator before any human sees them. Match the examples exactly."
            ),
            "",
        ]
        for a in self._actions.values():
            lines.append(f"### {a.type}")
            lines.append(f"Constraints: {a.params.describe()}.")
            for note in a.notes:
                lines.append(f"Note: {note}")
            if a.example is not None:
                lines.append("```json")
                lines.append(
                    json.dumps({"type": a.type, "params": a.example}, indent=2)
                )
                lines.append("```")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    # ---- snapshot export (consumed by the TypeScript mirror) -------------

    def export_snapshot(self) -> dict[str, Any]:
        return {
            "actions": [
                {
                    "type": a.type,
                    "description": a.description,
                    "required": a.params.required,
                    "one_of": a.params.one_of,
                    "optional": a.params.optional,
                    "types": {
                        k: _type_name(v) for k, v in a.params.types.items()
                    },
                    "reversible": a.reversible,
                    "has_inverse": a.inverse is not None,
                    "approval_target": a.approval_target,
                }
                for a in self._actions.values()
            ]
        }
