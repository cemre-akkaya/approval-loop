"""Core data types: proposals, actions, evidence, outcomes."""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal


class ProposalStatus(str, Enum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTED = "executed"
    FAILED = "failed"
    UNDONE = "undone"
    MEASURED = "measured"


class Decision(str, Enum):
    APPROVE = "approve"
    REJECT = "reject"
    MODIFY = "modify"


@dataclass
class DataPoint:
    label: str
    value: float | int | str
    unit: str | None = None
    trend: Literal["up", "down", "flat"] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "value": self.value, "unit": self.unit, "trend": self.trend}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> DataPoint:
        return cls(
            label=d.get("label", ""),
            value=d.get("value", ""),
            unit=d.get("unit"),
            trend=d.get("trend"),
        )


@dataclass
class EvidencePack:
    what: str
    why: str
    reversibility: str
    data_points: list[DataPoint] = field(default_factory=list)
    expected_impact: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "what": self.what,
            "why": self.why,
            "reversibility": self.reversibility,
            "data_points": [dp.to_dict() for dp in self.data_points],
            "expected_impact": self.expected_impact,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> EvidencePack:
        return cls(
            what=d.get("what", ""),
            why=d.get("why", ""),
            reversibility=d.get("reversibility", ""),
            data_points=[DataPoint.from_dict(x) for x in d.get("data_points", []) or []],
            expected_impact=d.get("expected_impact", "") or "",
        )


@dataclass
class ProposedAction:
    type: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"type": self.type, "params": self.params}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ProposedAction:
        return cls(type=d.get("type", ""), params=d.get("params", {}) or {})


def new_proposal_id() -> str:
    """Short opaque id. Not a semantic key: identity for dedup lives in dedup.signature."""
    return "p_" + secrets.token_hex(6)


def utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass
class Outcome:
    measured_at: datetime
    metrics: dict[str, Any] = field(default_factory=dict)
    verdict: Literal["improved", "no_change", "regressed", "unknown"] = "unknown"

    def to_dict(self) -> dict[str, Any]:
        return {
            "measured_at": self.measured_at.isoformat(),
            "metrics": self.metrics,
            "verdict": self.verdict,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Outcome:
        return cls(
            measured_at=datetime.fromisoformat(d["measured_at"]),
            metrics=d.get("metrics", {}),
            verdict=d.get("verdict", "unknown"),
        )


@dataclass
class Proposal:
    topic: str
    title: str
    description: str
    evidence: EvidencePack
    actions: list[ProposedAction]
    approval_target: str = "default"
    agent_id: str = "default"
    id: str = field(default_factory=new_proposal_id)
    status: ProposalStatus = ProposalStatus.PENDING
    self_eval_score: int = 0
    self_eval_answers: list[bool] = field(default_factory=list)
    created_at: datetime = field(default_factory=utcnow)
    decided_at: datetime | None = None
    decided_by: str | None = None
    decided_reason: str | None = None
    modified_actions: list[ProposedAction] | None = None  # Decision.MODIFY keeps both versions
    executed_at: datetime | None = None
    before_state: list[dict[str, Any]] = field(default_factory=list)
    after_state: list[dict[str, Any]] = field(default_factory=list)
    failure_count: int = 0
    outcome: Outcome | None = None

    @property
    def effective_actions(self) -> list[ProposedAction]:
        """What the dispatcher runs: the human-modified list when one exists."""
        return self.modified_actions if self.modified_actions is not None else self.actions

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "topic": self.topic,
            "title": self.title,
            "description": self.description,
            "evidence": self.evidence.to_dict(),
            "actions": [a.to_dict() for a in self.actions],
            "modified_actions": (
                [a.to_dict() for a in self.modified_actions]
                if self.modified_actions is not None
                else None
            ),
            "status": self.status.value,
            "approval_target": self.approval_target,
            "agent_id": self.agent_id,
            "self_eval_score": self.self_eval_score,
            "self_eval_answers": self.self_eval_answers,
            "created_at": self.created_at.isoformat(),
            "decided_at": self.decided_at.isoformat() if self.decided_at else None,
            "decided_by": self.decided_by,
            "decided_reason": self.decided_reason,
            "executed_at": self.executed_at.isoformat() if self.executed_at else None,
            "before_state": self.before_state,
            "after_state": self.after_state,
            "failure_count": self.failure_count,
            "outcome": self.outcome.to_dict() if self.outcome else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> Proposal:
        return cls(
            id=d["id"],
            topic=d["topic"],
            title=d.get("title", ""),
            description=d.get("description", ""),
            evidence=EvidencePack.from_dict(d.get("evidence", {})),
            actions=[ProposedAction.from_dict(a) for a in d.get("actions", [])],
            modified_actions=(
                [ProposedAction.from_dict(a) for a in d["modified_actions"]]
                if d.get("modified_actions") is not None
                else None
            ),
            status=ProposalStatus(d.get("status", "pending")),
            approval_target=d.get("approval_target", "default"),
            agent_id=d.get("agent_id", "default"),
            self_eval_score=d.get("self_eval_score", 0),
            self_eval_answers=list(d.get("self_eval_answers", [])),
            created_at=datetime.fromisoformat(d["created_at"]),
            decided_at=(
                datetime.fromisoformat(d["decided_at"]) if d.get("decided_at") else None
            ),
            decided_by=d.get("decided_by"),
            decided_reason=d.get("decided_reason"),
            executed_at=(
                datetime.fromisoformat(d["executed_at"]) if d.get("executed_at") else None
            ),
            before_state=list(d.get("before_state", [])),
            after_state=list(d.get("after_state", [])),
            failure_count=d.get("failure_count", 0),
            outcome=Outcome.from_dict(d["outcome"]) if d.get("outcome") else None,
        )
