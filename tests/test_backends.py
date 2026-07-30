"""Backend conformance: one shared suite parametrized across implementations."""

from datetime import timedelta

import pytest

from approval_loop import Decision, MemoryBackend, ProposalStatus, SqliteBackend
from approval_loop.dedup import signature
from approval_loop.feedback import SqliteFeedbackStore

from .conftest import make_proposal


@pytest.fixture(params=["memory", "sqlite"])
def queue(request, tmp_path):
    if request.param == "memory":
        yield MemoryBackend()
    else:
        backend = SqliteBackend(tmp_path / "test.db")
        yield backend
        backend.close()


def test_submit_get_roundtrip(queue):
    p = make_proposal()
    queue.submit(p)
    loaded = queue.get(p.id)
    assert loaded.title == p.title
    assert loaded.evidence.data_points[0].label == "views_wow"
    assert loaded.actions[0].params == {"shelf_id": 4021, "item_id": 88117}


def test_get_unknown_returns_none(queue):
    assert queue.get("p_nope") is None


def test_list_filters(queue):
    a = make_proposal(topic="shelf")
    b = make_proposal(topic="listing")
    queue.submit(a)
    queue.submit(b)
    assert [p.id for p in queue.list(topic="shelf")] == [a.id]
    assert len(queue.list(status=ProposalStatus.PENDING)) == 2
    assert queue.list(status=ProposalStatus.EXECUTED) == []
    assert len(queue.list(limit=1)) == 1
    assert len(queue.list(limit=10, offset=1)) == 1


def test_decide_approve_enqueues(queue):
    p = make_proposal()
    queue.submit(p)
    decided = queue.decide(p.id, Decision.APPROVE, by="cemre", reason="looks right")
    assert decided.status is ProposalStatus.APPROVED
    assert decided.decided_by == "cemre"
    assert queue.pop_execution() == p.id
    assert queue.pop_execution() is None


def test_decide_reject_does_not_enqueue(queue):
    p = make_proposal()
    queue.submit(p)
    queue.decide(p.id, Decision.REJECT, by="cemre", reason="no")
    assert queue.pop_execution() is None
    assert queue.get(p.id).status is ProposalStatus.REJECTED


def test_double_decide_raises(queue):
    from approval_loop import QueueError

    p = make_proposal()
    queue.submit(p)
    queue.decide(p.id, Decision.APPROVE, by="cemre")
    with pytest.raises(QueueError):
        queue.decide(p.id, Decision.REJECT, by="cemre")


def test_pending_and_rejected_signatures(queue):
    p = make_proposal()
    queue.submit(p)
    assert signature(p) in queue.pending_signatures("shelf")
    queue.decide(p.id, Decision.REJECT, by="cemre")
    assert signature(p) not in queue.pending_signatures("shelf")
    assert signature(p) in queue.rejected_signatures("shelf", since=timedelta(days=30))
    assert queue.rejected_signatures("shelf", since=timedelta(seconds=0)) in (set(),)


def test_recent_decisions(queue):
    p = make_proposal()
    queue.submit(p)
    queue.decide(p.id, Decision.REJECT, by="cemre", reason="never on flagship")
    recent = queue.recent_decisions(since=timedelta(days=1))
    assert [r.id for r in recent] == [p.id]
    rejected_only = queue.recent_decisions(since=timedelta(days=1), decision=Decision.REJECT)
    assert [r.id for r in rejected_only] == [p.id]
    approved_only = queue.recent_decisions(since=timedelta(days=1), decision=Decision.APPROVE)
    assert approved_only == []


def test_execution_queue_fifo(queue):
    a, b = make_proposal(), make_proposal(topic="listing")
    queue.submit(a)
    queue.submit(b)
    queue.enqueue_execution(a.id)
    queue.enqueue_execution(b.id)
    assert queue.pop_execution() == a.id
    assert queue.pop_execution() == b.id


class TestFeedbackStore:
    def test_learning_loop(self, tmp_path):
        store = SqliteFeedbackStore(tmp_path / "fb.db")
        p = make_proposal()
        record_id = store.record_proposal(p)
        store.record_decision(record_id, "reject", "we never do that on flagship shelves")
        p2 = make_proposal(title="Second")
        record_id2 = store.record_proposal(p2)
        store.record_decision(record_id2, "approve", None)
        store.record_outcome(record_id2, {"views_delta": 0.4})

        stats = store.approval_rate(agent_id="default")
        assert stats.proposed == 2 and stats.approved == 1 and stats.rejected == 1
        assert stats.approval_rate == 0.5

        block = store.learned_patterns("default")
        assert "50%" in block
        assert "we never do that on flagship shelves" in block
        assert "Outcome-tracked proposals so far: 1" in block
        store.close()

    def test_empty_store_returns_empty_block(self, tmp_path):
        store = SqliteFeedbackStore(tmp_path / "fb.db")
        assert store.learned_patterns("nobody") == ""
        store.close()

    def test_filter_by_action_type(self, tmp_path):
        store = SqliteFeedbackStore(tmp_path / "fb.db")
        record_id = store.record_proposal(make_proposal())
        store.record_decision(record_id, "approve", None)
        assert store.approval_rate(
            agent_id="default", action_type="attach_item_to_shelf"
        ).proposed == 1
        assert store.approval_rate(agent_id="default", action_type="unrelated").proposed == 0
        store.close()
