"""Approval queue protocol and shared decision logic."""

from __future__ import annotations

from datetime import timedelta
from typing import Protocol, runtime_checkable

from .dedup import signature
from .proposal import Decision, Proposal, ProposalStatus, ProposedAction, utcnow


class QueueError(Exception):
    pass


@runtime_checkable
class ApprovalQueue(Protocol):
    def submit(self, proposal: Proposal) -> str: ...

    def get(self, proposal_id: str) -> Proposal | None: ...

    def list(
        self,
        *,
        status: ProposalStatus | None = None,
        topic: str | None = None,
        approval_target: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Proposal]: ...

    def update(self, proposal: Proposal) -> None: ...

    def decide(
        self,
        proposal_id: str,
        decision: Decision,
        *,
        by: str,
        reason: str | None = None,
        modified_actions: list[ProposedAction] | None = None,
    ) -> Proposal: ...

    def pending_signatures(self, topic: str) -> set[str]: ...

    def rejected_signatures(self, topic: str, *, since: timedelta) -> set[str]: ...

    def recent_decisions(
        self, *, since: timedelta, decision: Decision | None = None
    ) -> list[Proposal]: ...

    def enqueue_execution(self, proposal_id: str) -> None: ...

    def pop_execution(self) -> str | None: ...


def apply_decision(
    queue: ApprovalQueue,
    proposal: Proposal,
    decision: Decision,
    *,
    by: str,
    reason: str | None = None,
    modified_actions: list[ProposedAction] | None = None,
) -> Proposal:
    """Shared state-transition logic used by every backend.

    On APPROVE the proposal is pushed onto the execution queue in the same
    call. MODIFY records both action lists — the diff between proposed and
    modified is the highest-signal training data in the system.
    """
    if proposal.status is not ProposalStatus.PENDING:
        raise QueueError(
            f"proposal {proposal.id} is {proposal.status.value}, only pending can be decided"
        )
    proposal.decided_at = utcnow()
    proposal.decided_by = by
    proposal.decided_reason = reason
    if decision is Decision.REJECT:
        proposal.status = ProposalStatus.REJECTED
        queue.update(proposal)
        return proposal
    if decision is Decision.MODIFY:
        if modified_actions is None:
            raise QueueError("Decision.MODIFY requires modified_actions")
        proposal.modified_actions = modified_actions
    proposal.status = ProposalStatus.APPROVED
    queue.update(proposal)
    queue.enqueue_execution(proposal.id)
    return proposal


def proposal_signature(proposal: Proposal) -> str:
    return signature(proposal)
