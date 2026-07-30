"""Dedup against pending AND recently-rejected work — not just executed.

Deduping only against executed work produces an infinite reproposal loop: the
observer sees the same condition every run, the generator writes the same
proposal, the human rejects it, nothing about the world changes, and next run
it comes back. Rejection is a signal that must persist, or the reviewer stops
reading the queue.
"""

from __future__ import annotations

from collections.abc import Callable

from .proposal import Proposal

SignatureFn = Callable[[Proposal], str]


def signature(proposal: Proposal) -> str:
    """`topic::action_type::sorted_scalar_param_values`, scalars only.

    Lists and dicts are unstable across runs (ordering, partial membership)
    and poison signature equality, so they are excluded.
    """
    parts = [proposal.topic]
    for action in sorted(proposal.actions, key=lambda a: a.type):
        scalars = sorted(
            f"{k}={v}"
            for k, v in action.params.items()
            if isinstance(v, (str, int, float, bool)) or v is None
        )
        parts.append(f"{action.type}::{','.join(scalars)}")
    return "::".join(parts)


class DedupIndex:
    """Tracks the three signature sets a new proposal must clear."""

    def __init__(
        self,
        pending: set[str] | None = None,
        rejected: set[str] | None = None,
        signature_fn: SignatureFn = signature,
    ) -> None:
        self.pending = set(pending or ())
        self.rejected = set(rejected or ())
        self.seen_this_run: set[str] = set()
        self.signature_fn = signature_fn

    def check(self, proposal: Proposal) -> str | None:
        """Return the drop reason, or None if the proposal is novel."""
        sig = self.signature_fn(proposal)
        if sig in self.seen_this_run:
            return "duplicate_in_run"
        if sig in self.pending:
            return "duplicate_pending"
        if sig in self.rejected:
            return "duplicate_rejected"
        self.seen_this_run.add(sig)
        return None
