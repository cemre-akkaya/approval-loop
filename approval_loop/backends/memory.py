"""In-memory queue backend, for tests and throwaway scripts."""

from __future__ import annotations

from collections import deque
from datetime import timedelta

from ..dedup import signature
from ..proposal import Decision, Proposal, ProposalStatus, ProposedAction, utcnow
from ..queue import apply_decision


class MemoryBackend:
    def __init__(self) -> None:
        self._proposals: dict[str, Proposal] = {}
        self._order: list[str] = []
        self._execution: deque[str] = deque()

    def submit(self, proposal: Proposal) -> str:
        self._proposals[proposal.id] = proposal
        self._order.append(proposal.id)
        return proposal.id

    def get(self, proposal_id: str) -> Proposal | None:
        return self._proposals.get(proposal_id)

    def list(
        self,
        *,
        status: ProposalStatus | None = None,
        topic: str | None = None,
        approval_target: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Proposal]:
        results = []
        for pid in self._order:
            p = self._proposals[pid]
            if status is not None and p.status is not status:
                continue
            if topic is not None and p.topic != topic:
                continue
            if approval_target is not None and p.approval_target != approval_target:
                continue
            results.append(p)
        return results[offset : offset + limit]

    def update(self, proposal: Proposal) -> None:
        self._proposals[proposal.id] = proposal

    def decide(
        self,
        proposal_id: str,
        decision: Decision,
        *,
        by: str,
        reason: str | None = None,
        modified_actions: list[ProposedAction] | None = None,
    ) -> Proposal:
        proposal = self._proposals[proposal_id]
        return apply_decision(
            self, proposal, decision, by=by, reason=reason, modified_actions=modified_actions
        )

    def pending_signatures(self, topic: str) -> set[str]:
        return {
            signature(p)
            for p in self.list(status=ProposalStatus.PENDING, topic=topic, limit=10_000)
        }

    def rejected_signatures(self, topic: str, *, since: timedelta) -> set[str]:
        cutoff = utcnow() - since
        return {
            signature(p)
            for p in self.list(status=ProposalStatus.REJECTED, topic=topic, limit=10_000)
            if p.decided_at and p.decided_at >= cutoff
        }

    def recent_decisions(
        self, *, since: timedelta, decision: Decision | None = None
    ) -> list[Proposal]:
        cutoff = utcnow() - since
        wanted: set[ProposalStatus] | None = None
        if decision is Decision.REJECT:
            wanted = {ProposalStatus.REJECTED}
        elif decision in (Decision.APPROVE, Decision.MODIFY):
            wanted = {
                ProposalStatus.APPROVED,
                ProposalStatus.EXECUTED,
                ProposalStatus.FAILED,
                ProposalStatus.UNDONE,
                ProposalStatus.MEASURED,
            }
        return [
            p
            for p in self._proposals.values()
            if p.decided_at
            and p.decided_at >= cutoff
            and (wanted is None or p.status in wanted)
        ]

    def enqueue_execution(self, proposal_id: str) -> None:
        self._execution.append(proposal_id)

    def pop_execution(self) -> str | None:
        try:
            return self._execution.popleft()
        except IndexError:
            return None
