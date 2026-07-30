"""SQLite queue backend: the zero-config default.

One file, WAL mode, CREATE TABLE IF NOT EXISTS on init. `pip install
approval-loop` then `ApprovalLoop()` must work with no services running.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from pathlib import Path

from ..dedup import signature
from ..proposal import Decision, Proposal, ProposalStatus, ProposedAction, utcnow
from ..queue import apply_decision

_SCHEMA = """
CREATE TABLE IF NOT EXISTS proposals (
    id TEXT PRIMARY KEY,
    topic TEXT NOT NULL,
    status TEXT NOT NULL,
    approval_target TEXT NOT NULL,
    agent_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_proposals_status_topic ON proposals (status, topic);
CREATE INDEX IF NOT EXISTS idx_proposals_agent_created ON proposals (agent_id, created_at);
CREATE INDEX IF NOT EXISTS idx_proposals_signature ON proposals (signature);
CREATE TABLE IF NOT EXISTS execution_queue (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    proposal_id TEXT NOT NULL
);
"""


class SqliteBackend:
    def __init__(self, path: str | Path = "approval_loop.db") -> None:
        self._conn = sqlite3.connect(str(path))
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------------

    def submit(self, proposal: Proposal) -> str:
        self._write(proposal)
        return proposal.id

    def get(self, proposal_id: str) -> Proposal | None:
        row = self._conn.execute(
            "SELECT payload FROM proposals WHERE id = ?", (proposal_id,)
        ).fetchone()
        return Proposal.from_dict(json.loads(row[0])) if row else None

    def list(
        self,
        *,
        status: ProposalStatus | None = None,
        topic: str | None = None,
        approval_target: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Proposal]:
        clauses, args = [], []
        if status is not None:
            clauses.append("status = ?")
            args.append(status.value)
        if topic is not None:
            clauses.append("topic = ?")
            args.append(topic)
        if approval_target is not None:
            clauses.append("approval_target = ?")
            args.append(approval_target)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self._conn.execute(
            f"SELECT payload FROM proposals {where} ORDER BY created_at LIMIT ? OFFSET ?",
            (*args, limit, offset),
        ).fetchall()
        return [Proposal.from_dict(json.loads(r[0])) for r in rows]

    def update(self, proposal: Proposal) -> None:
        self._write(proposal)

    def decide(
        self,
        proposal_id: str,
        decision: Decision,
        *,
        by: str,
        reason: str | None = None,
        modified_actions: list[ProposedAction] | None = None,
    ) -> Proposal:
        proposal = self.get(proposal_id)
        if proposal is None:
            raise KeyError(proposal_id)
        return apply_decision(
            self, proposal, decision, by=by, reason=reason, modified_actions=modified_actions
        )

    def pending_signatures(self, topic: str) -> set[str]:
        rows = self._conn.execute(
            "SELECT signature FROM proposals WHERE status = ? AND topic = ?",
            (ProposalStatus.PENDING.value, topic),
        ).fetchall()
        return {r[0] for r in rows}

    def rejected_signatures(self, topic: str, *, since: timedelta) -> set[str]:
        cutoff = (utcnow() - since).isoformat()
        rows = self._conn.execute(
            "SELECT signature FROM proposals "
            "WHERE status = ? AND topic = ? AND decided_at >= ?",
            (ProposalStatus.REJECTED.value, topic, cutoff),
        ).fetchall()
        return {r[0] for r in rows}

    def recent_decisions(
        self, *, since: timedelta, decision: Decision | None = None
    ) -> list[Proposal]:
        cutoff = (utcnow() - since).isoformat()
        rows = self._conn.execute(
            "SELECT payload FROM proposals WHERE decided_at >= ?", (cutoff,)
        ).fetchall()
        proposals = [Proposal.from_dict(json.loads(r[0])) for r in rows]
        if decision is Decision.REJECT:
            proposals = [p for p in proposals if p.status is ProposalStatus.REJECTED]
        elif decision in (Decision.APPROVE, Decision.MODIFY):
            proposals = [p for p in proposals if p.status is not ProposalStatus.REJECTED]
        return proposals

    def enqueue_execution(self, proposal_id: str) -> None:
        self._conn.execute(
            "INSERT INTO execution_queue (proposal_id) VALUES (?)", (proposal_id,)
        )
        self._conn.commit()

    def pop_execution(self) -> str | None:
        cur = self._conn.execute(
            "SELECT seq, proposal_id FROM execution_queue ORDER BY seq LIMIT 1"
        )
        row = cur.fetchone()
        if row is None:
            return None
        self._conn.execute("DELETE FROM execution_queue WHERE seq = ?", (row[0],))
        self._conn.commit()
        return row[1]

    # ------------------------------------------------------------------

    def _write(self, proposal: Proposal) -> None:
        self._conn.execute(
            "INSERT INTO proposals "
            "(id, topic, status, approval_target, agent_id, signature, created_at, decided_at, payload) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET "
            "status=excluded.status, decided_at=excluded.decided_at, payload=excluded.payload",
            (
                proposal.id,
                proposal.topic,
                proposal.status.value,
                proposal.approval_target,
                proposal.agent_id,
                signature(proposal),
                proposal.created_at.isoformat(),
                proposal.decided_at.isoformat() if proposal.decided_at else None,
                json.dumps(proposal.to_dict()),
            ),
        )
        self._conn.commit()
