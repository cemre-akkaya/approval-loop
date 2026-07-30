"""Programmatic self-evaluation: cheap deterministic predicates, not a judge LLM.

An LLM judge here costs a second call and grades its own homework. A fixed
rubric of checkable predicates is free, and storing the boolean vector (not
just the score) tells you *which* prompt instruction is being ignored over
time — a scalar cannot.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .proposal import Proposal


@dataclass(frozen=True)
class EvalCheck:
    name: str
    predicate: Callable[[Proposal, EvalContext], bool]


@dataclass
class EvalContext:
    """Signals the rubric may consult beyond the proposal itself."""

    rejected_signatures: set[str]
    signature: str
    blast_radius_cap: int = 25


def _has_data_points(p: Proposal, ctx: EvalContext) -> bool:
    return len(p.evidence.data_points) > 0


def _what_is_specific(p: Proposal, ctx: EvalContext) -> bool:
    return len(p.evidence.what.strip()) >= 30


def _reversibility_stated(p: Proposal, ctx: EvalContext) -> bool:
    text = p.evidence.reversibility.strip().lower()
    return len(text) >= 15 and text not in {"yes", "no", "reversible", "n/a", "none"}


def _not_recently_rejected(p: Proposal, ctx: EvalContext) -> bool:
    return ctx.signature not in ctx.rejected_signatures


def _blast_radius_ok(p: Proposal, ctx: EvalContext) -> bool:
    touched = set()
    for action in p.actions:
        for key, value in action.params.items():
            if isinstance(value, (str, int)) and (
                key.endswith("_id") or key in ("id", "resource_id")
            ):
                touched.add((key, value))
    return len(touched) <= ctx.blast_radius_cap


DEFAULT_RUBRIC: list[EvalCheck] = [
    EvalCheck("has_data_points", _has_data_points),
    EvalCheck("what_is_specific", _what_is_specific),
    EvalCheck("reversibility_stated", _reversibility_stated),
    EvalCheck("not_recently_rejected", _not_recently_rejected),
    EvalCheck("blast_radius_ok", _blast_radius_ok),
]

DEFAULT_THRESHOLD = 3


def self_evaluate(
    proposal: Proposal,
    ctx: EvalContext,
    rubric: list[EvalCheck] | None = None,
) -> tuple[int, list[bool]]:
    """Score a proposal against the rubric. Returns (score, per-check vector)."""
    checks = rubric if rubric is not None else DEFAULT_RUBRIC
    answers = [bool(check.predicate(proposal, ctx)) for check in checks]
    return sum(answers), answers
