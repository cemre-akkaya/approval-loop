"""Dispatcher: execute approved proposals, persist state per action, undo via inverses."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from .proposal import Proposal, ProposalStatus, utcnow
from .queue import ApprovalQueue
from .registry import ActionRegistry, Context

logger = logging.getLogger(__name__)


class DispatchError(Exception):
    pass


class UndoWindowExpired(DispatchError):
    pass


@dataclass
class ActionLogEntry:
    index: int
    type: str
    status: str  # success | skipped | failed | not_run
    before_state: dict[str, Any] = field(default_factory=dict)
    after_state: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


@dataclass
class ExecutionLog:
    proposal_id: str
    status: str  # executed | failed | dry_run
    entries: list[ActionLogEntry] = field(default_factory=list)


@dataclass
class UndoLog:
    proposal_id: str
    entries: list[ActionLogEntry] = field(default_factory=list)


class Dispatcher:
    def __init__(
        self,
        registry: ActionRegistry,
        queue: ApprovalQueue,
        ctx: Context | None = None,
        *,
        max_failures: int = 3,
    ) -> None:
        self.registry = registry
        self.queue = queue
        self.ctx = ctx or Context()
        self.max_failures = max_failures

    def execute(self, proposal_id: str, *, dry_run: bool = False) -> ExecutionLog:
        proposal = self._require(proposal_id)
        if proposal.status is not ProposalStatus.APPROVED and not dry_run:
            raise DispatchError(
                f"proposal {proposal_id} is {proposal.status.value}, not approved"
            )

        if dry_run:
            return self._dry_run(proposal)

        log = ExecutionLog(proposal_id=proposal_id, status="executed")
        failed = False
        for i, action in enumerate(proposal.effective_actions):
            registered = self.registry.get(action.type)
            if registered is None:
                # Should have been caught upstream; a silent no-op here is the
                # exact bug this library exists to prevent, so it fails loudly.
                entry = ActionLogEntry(
                    i, action.type, "failed", error=f"no handler for '{action.type}'"
                )
                log.entries.append(entry)
                failed = True
            else:
                entry = self._run_action(i, action.type, registered.handler, action.params)
                log.entries.append(entry)
                failed = entry.status == "failed"

            # Persist every action's states before the next action starts:
            # half-applied is bad; half-applied-and-invisible is worse.
            proposal.before_state = [e.before_state for e in log.entries]
            proposal.after_state = [e.after_state for e in log.entries]
            self.queue.update(proposal)

            if failed:
                for j, later in enumerate(
                    proposal.effective_actions[i + 1 :], start=i + 1
                ):
                    log.entries.append(ActionLogEntry(j, later.type, "not_run"))
                break

        if failed:
            log.status = "failed"
            proposal.failure_count += 1
            if proposal.failure_count >= self.max_failures:
                # Unbounded retry against a permanently-broken handler fills
                # logs and hides real work: cap it and surface the last error.
                proposal.status = ProposalStatus.REJECTED
                proposal.decided_reason = (
                    f"auto-rejected after {proposal.failure_count} failures: "
                    f"{next(e.error for e in reversed(log.entries) if e.error)}"
                )
            else:
                proposal.status = ProposalStatus.APPROVED
                self.queue.enqueue_execution(proposal.id)
            self.queue.update(proposal)
        else:
            proposal.status = ProposalStatus.EXECUTED
            proposal.executed_at = utcnow()
            self.queue.update(proposal)
        return log

    def undo(self, proposal_id: str) -> UndoLog:
        proposal = self._require(proposal_id)
        if proposal.status is not ProposalStatus.EXECUTED:
            raise DispatchError(
                f"proposal {proposal_id} is {proposal.status.value}; only executed can be undone"
            )
        log = UndoLog(proposal_id=proposal_id)
        actions = proposal.effective_actions
        # Inverses run in reverse order of the original action list.
        for i in reversed(range(len(actions))):
            action = actions[i]
            registered = self.registry.get(action.type)
            before = proposal.before_state[i] if i < len(proposal.before_state) else {}
            after = proposal.after_state[i] if i < len(proposal.after_state) else {}
            if registered is None or registered.inverse is None:
                log.entries.append(
                    ActionLogEntry(i, action.type, "skipped", error="no inverse registered")
                )
                continue
            if registered.undo_window is not None:
                executed_at = proposal.executed_at or proposal.created_at
                if utcnow() - executed_at > registered.undo_window:
                    # Captured before_state decays: the world moved on and
                    # blind restoration causes a second incident.
                    raise UndoWindowExpired(
                        f"undo window of {registered.undo_window} expired for "
                        f"'{action.type}' on proposal {proposal_id}"
                    )
            if not after or after.get("skipped"):
                log.entries.append(ActionLogEntry(i, action.type, "skipped"))
                continue
            try:
                registered.inverse(before, after, self.ctx)
                log.entries.append(
                    ActionLogEntry(i, action.type, "success", before, after)
                )
            except Exception as exc:  # noqa: BLE001 - recorded, not swallowed
                log.entries.append(
                    ActionLogEntry(i, action.type, "failed", before, after, str(exc))
                )
        proposal.status = ProposalStatus.UNDONE
        self.queue.update(proposal)
        return log

    def drain_once(self) -> tuple[list[str], list[str]]:
        """Pop until empty, then exit. The scheduler owns the cadence; a
        crashed worker self-heals on the next tick instead of staying down."""
        succeeded: list[str] = []
        failed: list[str] = []
        while (proposal_id := self.queue.pop_execution()) is not None:
            try:
                log = self.execute(proposal_id)
            except DispatchError as exc:
                logger.warning("drain_once: %s", exc)
                failed.append(proposal_id)
                continue
            (succeeded if log.status == "executed" else failed).append(proposal_id)
        return succeeded, failed

    # ------------------------------------------------------------------

    def _run_action(
        self, index: int, action_type: str, handler, params: dict[str, Any]
    ) -> ActionLogEntry:
        try:
            result = handler(params, self.ctx)
        except Exception as exc:  # noqa: BLE001 - the log is the channel
            return ActionLogEntry(index, action_type, "failed", error=str(exc))
        status = "skipped" if result.after_state.get("skipped") else "success"
        return ActionLogEntry(
            index, action_type, status, result.before_state, result.after_state
        )

    def _dry_run(self, proposal: Proposal) -> ExecutionLog:
        log = ExecutionLog(proposal_id=proposal.id, status="dry_run")
        for i, action in enumerate(proposal.effective_actions):
            registered = self.registry.get(action.type)
            if registered is None:
                log.entries.append(
                    ActionLogEntry(
                        i, action.type, "failed", error=f"no handler for '{action.type}'"
                    )
                )
                continue
            ok, violation = registered.params.validate(action.params)
            log.entries.append(
                ActionLogEntry(
                    i,
                    action.type,
                    "success" if ok else "failed",
                    error=violation,
                )
            )
        return log

    def _require(self, proposal_id: str) -> Proposal:
        proposal = self.queue.get(proposal_id)
        if proposal is None:
            raise DispatchError(f"unknown proposal {proposal_id}")
        return proposal
