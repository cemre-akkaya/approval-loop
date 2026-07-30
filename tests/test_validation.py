from hypothesis import given
from hypothesis import strategies as st

from approval_loop import ParamSchema
from approval_loop.validation import validate_params, validate_vocabulary


def raw(actions):
    return {"topic": "shelf", "title": "t", "actions": actions}


class TestVocabulary:
    def test_known_type_passes(self, registry):
        result = validate_vocabulary(
            raw([{"type": "rename_shelf", "params": {}}]), registry
        )
        assert result.ok

    def test_unknown_type_rejected(self, registry):
        result = validate_vocabulary(
            raw([{"type": "merge_shelves", "params": {}}]), registry
        )
        assert not result.ok
        assert "merge_shelves" in result.violations[0]

    def test_missing_type_key(self, registry):
        result = validate_vocabulary(raw([{"params": {}}]), registry)
        assert not result.ok

    def test_empty_action_list(self, registry):
        result = validate_vocabulary(raw([]), registry)
        assert not result.ok

    def test_actions_not_a_list(self, registry):
        result = validate_vocabulary({"actions": "rename_shelf"}, registry)
        assert not result.ok

    def test_mixed_valid_invalid(self, registry):
        result = validate_vocabulary(
            raw(
                [
                    {"type": "rename_shelf", "params": {}},
                    {"type": "reorder_shelf", "params": {}},
                ]
            ),
            registry,
        )
        assert not result.ok
        assert len(result.violations) == 1


class TestParams:
    def test_valid_params_pass(self, registry):
        result = validate_params(
            raw([{"type": "rename_shelf", "params": {"shelf_id": 1, "name": "x"}}]),
            registry,
        )
        assert result.ok

    def test_missing_required(self, registry):
        result = validate_params(
            raw([{"type": "rename_shelf", "params": {"shelf_id": 1}}]), registry
        )
        assert not result.ok
        assert "name" in result.violations[0]

    def test_wrong_scalar_type(self, registry):
        result = validate_params(
            raw([{"type": "rename_shelf", "params": {"shelf_id": "abc", "name": "x"}}]),
            registry,
        )
        assert not result.ok
        assert "shelf_id" in result.violations[0]

    def test_unknown_type_skipped_here(self, registry):
        # vocabulary validation owns unknown types; params must not double-count
        result = validate_params(raw([{"type": "nope", "params": {}}]), registry)
        assert result.ok


class TestParamSchema:
    def test_one_of_unsatisfied(self):
        schema = ParamSchema(one_of=[["member_ids"], ["rule"]])
        ok, violation = schema.validate({"foo": 1})
        assert not ok and "alternative" in violation

    def test_one_of_satisfied_by_second_alternative(self):
        schema = ParamSchema(one_of=[["member_ids"], ["rule"]])
        ok, _ = schema.validate({"rule": "views > 10"})
        assert ok

    def test_none_on_typed_key_allowed(self):
        schema = ParamSchema(types={"name": str})
        ok, _ = schema.validate({"name": None})
        assert ok

    def test_extra_unknown_keys_allowed(self):
        schema = ParamSchema(required=["a"])
        ok, _ = schema.validate({"a": 1, "b": 2})
        assert ok

    def test_bool_is_not_int(self):
        schema = ParamSchema(types={"count": int})
        ok, violation = schema.validate({"count": True})
        assert not ok and "bool" in violation

    def test_non_dict_params(self):
        ok, _violation = ParamSchema().validate(["not", "a", "dict"])
        assert not ok

    @given(
        params=st.dictionaries(
            st.text(max_size=8),
            st.one_of(
                st.none(),
                st.booleans(),
                st.integers(),
                st.floats(allow_nan=False),
                st.text(max_size=10),
                st.lists(st.integers(), max_size=3),
            ),
            max_size=6,
        ),
        required=st.lists(st.text(max_size=8), max_size=3),
    )
    def test_never_raises(self, params, required):
        schema = ParamSchema(required=required, types={k: int for k in required})
        ok, violation = schema.validate(params)
        assert isinstance(ok, bool)
        assert violation is None or isinstance(violation, str)
