"""Cleanup: rescue the queue after handlers change underneath it.

Proposals that fail validation *after* they were queued (a handler got
deleted, a schema tightened) are stuck: the daemon only auto-rejects what it
pops, and nothing pops a pending item. This walks every pending proposal and
rejects the now-invalid ones. Re-runnable by construction: as handlers get
added back, re-running rescues nothing and rejects less.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .proposal import Decision, ProposalStatus
from .queue import ApprovalQueue
from .registry import ActionRegistry


@dataclass
class CleanupResult:
    checked: int = 0
    rejected: list[tuple[str, str]] = field(default_factory=list)  # (proposal_id, reason)
    by_topic: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    applied: bool = False

    def render(self) -> str:
        mode = "APPLIED" if self.applied else "DRY RUN (pass --apply to reject)"
        lines = [
            f"Cleanup {mode}: {self.checked} pending checked, {len(self.rejected)} invalid."
        ]
        for topic, count in sorted(self.by_topic.items()):
            lines.append(f"  {topic}: {count}")
        for pid, reason in self.rejected[:50]:
            lines.append(f"  - {pid}: {reason}")
        return "\n".join(lines)


def cleanup(
    queue: ApprovalQueue, registry: ActionRegistry, *, apply: bool = False
) -> CleanupResult:
    result = CleanupResult(applied=apply)
    for proposal in queue.list(status=ProposalStatus.PENDING, limit=10_000):
        result.checked += 1
        reason = None
        for action in proposal.actions:
            registered = registry.get(action.type)
            if registered is None:
                reason = f"action type '{action.type}' is no longer registered"
                break
            ok, violation = registered.params.validate(action.params)
            if not ok:
                reason = f"params now violate schema: {violation}"
                break
        if reason is None:
            continue
        result.rejected.append((proposal.id, reason))
        result.by_topic[proposal.topic] += 1
        if apply:
            queue.decide(
                proposal.id, Decision.REJECT, by="cleanup", reason=f"cleanup: {reason}"
            )
    return result
