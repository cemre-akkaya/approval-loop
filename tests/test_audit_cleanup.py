from approval_loop import MemoryBackend, ProposedAction, audit, cleanup
from approval_loop.proposal import ProposalStatus

from .conftest import make_proposal


def seeded_queue():
    """Known split: 1 executable, 1 unregistered, 1 param mismatch, 1 duplicate."""
    queue = MemoryBackend()
    queue.submit(make_proposal())  # executable
    queue.submit(
        make_proposal(
            title="Merge shelves",
            actions=[ProposedAction("merge_shelves", {"shelf_ids": [1, 2]})],
        )
    )  # unregistered
    queue.submit(
        make_proposal(
            title="Rename with wrong params",
            actions=[ProposedAction("rename_shelf", {"title": "Summer"})],
        )
    )  # param mismatch: `title` instead of required `name`
    queue.submit(make_proposal())  # duplicate signature of the first
    return queue


def test_audit_exact_counts(registry):
    report = audit.run(seeded_queue(), registry)
    assert report.total_proposals == 4
    assert report.total_actions == 4
    assert report.executable_actions == 2  # first + its duplicate both validate
    assert report.effective_coverage == 0.5
    assert report.unregistered_types[0]["type"] == "merge_shelves"
    assert report.param_mismatches[0]["type"] == "rename_shelf"
    assert "name" in report.param_mismatches[0]["most_common_violation"]
    assert len(report.duplicate_signatures) == 1


def test_audit_renderers(registry):
    report = audit.run(seeded_queue(), registry)
    md = audit.render_markdown(report)
    assert "Effective coverage" in md and "merge_shelves" in md
    assert "Coverage audit" in audit.render_table(report)
    assert '"effective_coverage": 0.5' in audit.render_json(report)


def test_audit_reversibility_gap():
    from approval_loop.registry import ActionRegistry, ParamSchema

    reg = ActionRegistry()

    @reg.register("publish_record", description="x", params=ParamSchema(), reversible=True)
    def publish(params, ctx):
        raise NotImplementedError

    report = audit.run(MemoryBackend(), reg)
    assert any("publish_record" in g for g in report.reversibility_gaps)


def test_audit_contradiction_detection(registry):
    # register a detach action so both verbs are executable
    from approval_loop.registry import ActionResult, ParamSchema

    @registry.register(
        "detach_item_to_shelf",
        description="Detach an item.",
        params=ParamSchema(required=["shelf_id", "item_id"]),
    )
    def detach(params, ctx):
        return ActionResult({}, {})

    queue = MemoryBackend()
    queue.submit(make_proposal())
    queue.submit(
        make_proposal(
            title="Detach the same item",
            actions=[
                ProposedAction(
                    "detach_item_to_shelf", {"shelf_id": 4021, "item_id": 88117}
                )
            ],
        )
    )
    report = audit.run(queue, registry)
    assert report.contradictions


def test_cleanup_dry_run_then_apply(registry):
    queue = seeded_queue()
    dry = cleanup(queue, registry, apply=False)
    assert dry.checked == 4
    assert len(dry.rejected) == 2  # unregistered + mismatch
    assert not dry.applied
    # dry run must not mutate
    assert len(queue.list(status=ProposalStatus.PENDING)) == 4

    applied = cleanup(queue, registry, apply=True)
    assert len(applied.rejected) == 2
    assert len(queue.list(status=ProposalStatus.PENDING)) == 2
    assert len(queue.list(status=ProposalStatus.REJECTED)) == 2

    # re-runnable by construction: second apply rejects nothing
    again = cleanup(queue, registry, apply=True)
    assert again.rejected == []
