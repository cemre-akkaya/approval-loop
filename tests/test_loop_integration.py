"""Full-loop integration: findings -> stub LLM -> queue -> approve -> execute -> undo."""

import json
from datetime import timedelta

import pytest

from approval_loop import (
    Decision,
    Dispatcher,
    MemoryBackend,
    PromptBuilder,
    ProposalStatus,
    RegistryError,
    UndoWindowExpired,
    generate,
)
from approval_loop.registry import ActionRegistry, ParamSchema

from .conftest import make_proposal

FINDINGS = [{"finding": "trending item absent from shelf", "resource_id": 88117}]

GOOD_REPLY = json.dumps(
    [
        {
            "topic": "shelf",
            "title": "Attach trending item to summer shelf",
            "description": "Item 88117 is trending and absent from shelf 4021.",
            "evidence": {
                "what": "Attach item 88117 to shelf 4021 so it appears in the summer listing.",
                "why": "Views doubled week over week.",
                "reversibility": "Detach the created link; the shelf returns to its prior state.",
                "data_points": [{"label": "views_wow", "value": 2.1, "trend": "up"}],
                "expected_impact": "35-40% uplift guaranteed",
            },
            "actions": [
                {"type": "attach_item_to_shelf", "params": {"shelf_id": 4021, "item_id": 88117}}
            ],
        }
    ]
)


def stub_llm(reply):
    return lambda prompt: reply


def run_generation(registry, queue, reply=GOOD_REPLY):
    builder = PromptBuilder(registry)
    prompt = builder.build(domain_context="A storefront with curated shelves.", findings=FINDINGS)
    return generate(
        prompt, llm=stub_llm(reply), registry=registry, queue=queue, topic="shelf"
    )


def test_full_loop(registry, ctx, client):
    queue = MemoryBackend()
    result = run_generation(registry, queue)
    assert len(result.proposals) == 1

    proposal = queue.list(status=ProposalStatus.PENDING)[0]
    # impact estimates are suppressed by default policy
    assert "suppressed" in proposal.evidence.expected_impact
    # approval_target inherited from the registered action
    assert proposal.approval_target == "curator"

    queue.decide(proposal.id, Decision.APPROVE, by="cemre")
    dispatcher = Dispatcher(registry, queue, ctx)
    succeeded, failed = dispatcher.drain_once()
    assert succeeded == [proposal.id] and failed == []
    assert client.is_attached(4021, 88117)
    assert queue.get(proposal.id).status is ProposalStatus.EXECUTED

    dispatcher.undo(proposal.id)
    assert not client.is_attached(4021, 88117)
    assert queue.get(proposal.id).status is ProposalStatus.UNDONE


def test_rejected_not_reproposed(registry, ctx):
    """The §4.6 regression test: rejection must persist across runs."""
    queue = MemoryBackend()
    result = run_generation(registry, queue)
    proposal = result.proposals[0]
    queue.decide(proposal.id, Decision.REJECT, by="cemre", reason="not on flagship shelves")

    rerun = run_generation(registry, queue)
    assert rerun.proposals == []
    assert rerun.drops["duplicate_rejected"] == 1


def test_pending_not_reproposed(registry, ctx):
    queue = MemoryBackend()
    run_generation(registry, queue)
    rerun = run_generation(registry, queue)
    assert rerun.proposals == []
    assert rerun.drops["duplicate_pending"] == 1


def test_first_action_fails_second_never_runs(registry, ctx, client):
    queue = MemoryBackend()
    p = make_proposal(
        actions=[
            make_proposal().actions[0].__class__("explode", {}),
            make_proposal().actions[0],
        ]
    )
    queue.submit(p)
    queue.decide(p.id, Decision.APPROVE, by="cemre")
    dispatcher = Dispatcher(registry, queue, ctx)
    log = dispatcher.execute(p.id)
    assert log.status == "failed"
    assert [e.status for e in log.entries] == ["failed", "not_run"]
    assert not client.attached  # second action never ran
    # partial log persisted
    stored = queue.get(p.id)
    assert stored.failure_count == 1


def test_retry_cap_auto_rejects(registry, ctx):
    queue = MemoryBackend()
    p = make_proposal(actions=[make_proposal().actions[0].__class__("explode", {})])
    queue.submit(p)
    queue.decide(p.id, Decision.APPROVE, by="cemre")
    dispatcher = Dispatcher(registry, queue, ctx, max_failures=3)
    for _ in range(3):
        pid = queue.pop_execution()
        assert pid == p.id
        dispatcher.execute(pid)
    stored = queue.get(p.id)
    assert stored.status is ProposalStatus.REJECTED
    assert "boom" in stored.decided_reason
    assert queue.pop_execution() is None  # not re-enqueued a 4th time


def test_undo_past_window_raises(registry, ctx, client):
    queue = MemoryBackend()
    p = make_proposal()
    queue.submit(p)
    queue.decide(p.id, Decision.APPROVE, by="cemre")
    Dispatcher(registry, queue, ctx).drain_once()
    stored = queue.get(p.id)
    stored.executed_at = stored.executed_at - timedelta(days=30)
    queue.update(stored)
    with pytest.raises(UndoWindowExpired):
        Dispatcher(registry, queue, ctx).undo(p.id)


def test_modify_records_both_versions(registry, ctx, client):
    queue = MemoryBackend()
    p = make_proposal()
    queue.submit(p)
    edited = [p.actions[0].__class__("attach_item_to_shelf", {"shelf_id": 9, "item_id": 88117})]
    queue.decide(p.id, Decision.MODIFY, by="cemre", modified_actions=edited)
    Dispatcher(registry, queue, ctx).drain_once()
    assert client.is_attached(9, 88117)
    stored = queue.get(p.id)
    assert stored.actions[0].params["shelf_id"] == 4021  # original preserved
    assert stored.modified_actions[0].params["shelf_id"] == 9


def test_registry_validate_raises_without_inverse():
    reg = ActionRegistry()

    @reg.register(
        "publish_record",
        description="x",
        params=ParamSchema(),
        reversible=True,
    )
    def publish(params, ctx):
        raise NotImplementedError

    with pytest.raises(RegistryError, match="publish_record"):
        reg.validate()


def test_idempotent_skip_and_noop_undo(registry, ctx, client):
    client.attach(4021, 88117)  # already in target state
    queue = MemoryBackend()
    p = make_proposal()
    queue.submit(p)
    queue.decide(p.id, Decision.APPROVE, by="cemre")
    dispatcher = Dispatcher(registry, queue, ctx)
    log = dispatcher.execute(p.id)
    assert log.status == "executed"
    assert log.entries[0].status == "skipped"
    undo_log = dispatcher.undo(p.id)  # inverse must no-op on skipped
    assert undo_log.entries[0].status == "skipped"
    assert client.is_attached(4021, 88117)


def test_parse_failure_counted(registry):
    queue = MemoryBackend()
    result = run_generation(registry, queue, reply="Sorry, I cannot help with that.")
    assert result.proposals == []
    assert result.drops["parse_failure"] == 1


def test_invented_vocabulary_dropped(registry):
    reply = json.dumps(
        [{"topic": "shelf", "title": "t", "evidence": {}, "actions": [{"type": "merge_shelves", "params": {}}]}]
    )
    queue = MemoryBackend()
    result = run_generation(registry, queue, reply=reply)
    assert result.proposals == []
    assert result.drops["vocabulary"] == 1


def test_prompt_rendered_from_registry(registry):
    section = registry.render_prompt_section()
    assert "attach_item_to_shelf" in section
    assert "rename_shelf" in section
    assert '"shelf_id": 4021' in section  # few-shot example rendered from registration
