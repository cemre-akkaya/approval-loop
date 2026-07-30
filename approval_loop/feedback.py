"""Feedback store: the cheapest useful learning loop that exists.

No fine-tuning, no embeddings. `learned_patterns()` returns a
prompt-injectable text block, so the reviewer's free-text "no, we never do
that on flagship listings" reaches the model verbatim on the next run.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .proposal import Proposal, utcnow


@dataclass
class RateStats:
    proposed: int
    approved: int
    rejected: int

    @property
    def approval_rate(self) -> float:
        decided = self.approved + self.rejected
        return self.approved / decided if decided else 0.0


@runtime_checkable
class FeedbackStore(Protocol):
    def record_proposal(self, p: Proposal) -> int: ...

    def record_decision(self, record_id: int, decision: str, reason: str | None) -> None: ...

    def record_outcome(self, record_id: int, outcome: dict[str, Any]) -> None: ...

    def approval_rate(self, *, agent_id: str, action_type: str | None = None) -> RateStats: ...

    def learned_patterns(self, agent_id: str) -> str: ...


class SqliteFeedbackStore:
    def __init__(self, path: str | Path = "approval_loop.db") -> None:
        self._conn = sqlite3.connect(str(path))
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                proposal_id TEXT NOT NULL,
                agent_id TEXT NOT NULL,
                topic TEXT NOT NULL,
                action_types TEXT NOT NULL,
                created_at TEXT NOT NULL,
                decision TEXT,
                reason TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_feedback_agent ON feedback (agent_id, created_at);
            CREATE TABLE IF NOT EXISTS outcomes (
                record_id INTEGER PRIMARY KEY,
                measured_at TEXT NOT NULL,
                outcome TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def record_proposal(self, p: Proposal) -> int:
        cur = self._conn.execute(
            "INSERT INTO feedback (proposal_id, agent_id, topic, action_types, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                p.id,
                p.agent_id,
                p.topic,
                json.dumps(sorted({a.type for a in p.actions})),
                p.created_at.isoformat(),
            ),
        )
        self._conn.commit()
        return int(cur.lastrowid)

    def record_decision(self, record_id: int, decision: str, reason: str | None) -> None:
        self._conn.execute(
            "UPDATE feedback SET decision = ?, reason = ? WHERE id = ?",
            (decision, reason, record_id),
        )
        self._conn.commit()

    def record_outcome(self, record_id: int, outcome: dict[str, Any]) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO outcomes (record_id, measured_at, outcome) VALUES (?, ?, ?)",
            (record_id, utcnow().isoformat(), json.dumps(outcome)),
        )
        self._conn.commit()

    def approval_rate(self, *, agent_id: str, action_type: str | None = None) -> RateStats:
        rows = self._conn.execute(
            "SELECT action_types, decision FROM feedback WHERE agent_id = ?", (agent_id,)
        ).fetchall()
        proposed = approved = rejected = 0
        for action_types_json, decision in rows:
            if action_type is not None and action_type not in json.loads(action_types_json):
                continue
            proposed += 1
            if decision in ("approve", "modify"):
                approved += 1
            elif decision == "reject":
                rejected += 1
        return RateStats(proposed, approved, rejected)

    def learned_patterns(self, agent_id: str) -> str:
        rows = self._conn.execute(
            "SELECT f.action_types, f.decision, f.reason, o.record_id IS NOT NULL "
            "FROM feedback f LEFT JOIN outcomes o ON o.record_id = f.id "
            "WHERE f.agent_id = ?",
            (agent_id,),
        ).fetchall()
        if not rows:
            return ""
        stats = self.approval_rate(agent_id=agent_id)
        rejections_by_type: Counter[str] = Counter()
        reasons: list[str] = []
        measured = 0
        for action_types_json, decision, reason, has_outcome in rows:
            if decision == "reject":
                for t in json.loads(action_types_json):
                    rejections_by_type[t] += 1
                if reason:
                    reasons.append(reason.strip())
            if has_outcome:
                measured += 1
        lines = [
            (
                f"Historical approval rate: {stats.approval_rate:.0%} "
                f"({stats.approved} approved / {stats.rejected} rejected "
                f"of {stats.proposed} proposals)."
            ),
        ]
        if rejections_by_type:
            top = ", ".join(f"{t} ({n}x)" for t, n in rejections_by_type.most_common(5))
            lines.append(f"Most-rejected action types: {top}.")
        if reasons:
            lines.append("Reviewer rejection reasons (verbatim, avoid repeating these):")
            for r in dict.fromkeys(reasons):  # unique, order-preserving
                lines.append(f"- {r}")
        lines.append(f"Outcome-tracked proposals so far: {measured}.")
        return "\n".join(lines)
