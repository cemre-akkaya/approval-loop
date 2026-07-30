from approval_loop import DedupIndex, EvalCheck, EvalContext, ProposedAction, self_evaluate
from approval_loop.dedup import signature
from approval_loop.evaluation import DEFAULT_RUBRIC
from approval_loop.normalize import is_infrastructure_error, normalize_findings

from .conftest import make_proposal


def eval_ctx(p, rejected=None):
    return EvalContext(rejected_signatures=rejected or set(), signature=signature(p))


class TestSelfEvaluate:
    def test_good_proposal_passes_all(self):
        p = make_proposal()
        score, answers = self_evaluate(p, eval_ctx(p))
        assert score == len(DEFAULT_RUBRIC)
        assert all(answers)

    def test_no_data_points_fails_that_check(self):
        p = make_proposal()
        p.evidence.data_points = []
        score, answers = self_evaluate(p, eval_ctx(p))
        assert not answers[0]
        assert score == len(DEFAULT_RUBRIC) - 1

    def test_vague_what_fails(self):
        p = make_proposal()
        p.evidence.what = "fix shelf"
        _, answers = self_evaluate(p, eval_ctx(p))
        assert not answers[1]

    def test_trivial_reversibility_fails(self):
        p = make_proposal()
        p.evidence.reversibility = "yes"
        _, answers = self_evaluate(p, eval_ctx(p))
        assert not answers[2]

    def test_recently_rejected_fails(self):
        p = make_proposal()
        _, answers = self_evaluate(p, eval_ctx(p, rejected={signature(p)}))
        assert not answers[3]

    def test_blast_radius_cap(self):
        p = make_proposal(
            actions=[
                ProposedAction("attach_item_to_shelf", {"shelf_id": i, "item_id": i})
                for i in range(100)
            ]
        )
        _, answers = self_evaluate(p, eval_ctx(p))
        assert not answers[4]

    def test_custom_rubric(self):
        p = make_proposal()
        rubric = [EvalCheck("always_no", lambda p, ctx: False)]
        score, answers = self_evaluate(p, eval_ctx(p), rubric)
        assert score == 0 and answers == [False]


class TestSignature:
    def test_param_order_independence(self):
        a = make_proposal(
            actions=[ProposedAction("x", {"a": 1, "b": 2})]
        )
        b = make_proposal(
            actions=[ProposedAction("x", {"b": 2, "a": 1})]
        )
        assert signature(a) == signature(b)

    def test_list_params_excluded(self):
        a = make_proposal(actions=[ProposedAction("x", {"a": 1, "ids": [1, 2]})])
        b = make_proposal(actions=[ProposedAction("x", {"a": 1, "ids": [2, 1]})])
        assert signature(a) == signature(b)

    def test_near_miss_no_collision(self):
        a = make_proposal(actions=[ProposedAction("x", {"a": 1})])
        b = make_proposal(actions=[ProposedAction("x", {"a": 2})])
        assert signature(a) != signature(b)

    def test_topic_scoped(self):
        a = make_proposal(topic="shelf")
        b = make_proposal(topic="listing")
        assert signature(a) != signature(b)


class TestDedupIndex:
    def test_duplicate_in_run(self):
        index = DedupIndex()
        p = make_proposal()
        assert index.check(p) is None
        assert index.check(make_proposal()) == "duplicate_in_run"

    def test_duplicate_pending(self):
        p = make_proposal()
        index = DedupIndex(pending={signature(p)})
        assert index.check(p) == "duplicate_pending"

    def test_duplicate_rejected(self):
        p = make_proposal()
        index = DedupIndex(rejected={signature(p)})
        assert index.check(p) == "duplicate_rejected"

    def test_custom_signature_fn(self):
        index = DedupIndex(signature_fn=lambda p: p.title)
        assert index.check(make_proposal()) is None
        assert index.check(make_proposal(topic="other")) == "duplicate_in_run"


class TestNormalize:
    def test_infrastructure_dropped_business_kept(self):
        result = normalize_findings(
            [
                {"finding": "shelf 4021 missing trending item", "shelf_id": 4021},
                {"finding": "upstream request timed out after 30s"},
                {"finding": "connection reset by peer"},
            ]
        )
        assert len(result.findings) == 1
        assert result.dropped_count == 2

    def test_identity_canonicalized(self):
        result = normalize_findings([{"finding": "x", "item_id": 88117}])
        entry = result.findings[0]
        assert entry["resource_id"] == 88117
        assert entry["resource_type"] == "item"
        assert "item_id" not in entry

    def test_existing_resource_id_untouched(self):
        result = normalize_findings(
            [{"finding": "x", "resource_id": 5, "shelf_id": 9}]
        )
        assert result.findings[0]["resource_id"] == 5

    def test_string_findings_accepted(self):
        result = normalize_findings(["rate limit hit on upstream", "shelf 3 is empty"])
        assert result.dropped_count == 1
        assert result.findings[0]["finding"] == "shelf 3 is empty"

    def test_is_infrastructure_error(self):
        assert is_infrastructure_error("Traceback (most recent call last): ...")
        assert not is_infrastructure_error("item 4 has no description")
