import json

from approval_loop.parsing import multi_tier_json_parse

PROPOSALS = [{"topic": "shelf", "actions": [{"type": "x", "params": {}}]}]


def test_bare_json():
    assert multi_tier_json_parse(json.dumps(PROPOSALS)) == PROPOSALS


def test_fenced():
    text = "```\n" + json.dumps(PROPOSALS) + "\n```"
    assert multi_tier_json_parse(text) == PROPOSALS


def test_fenced_with_language_tag():
    text = "```json\n" + json.dumps(PROPOSALS) + "\n```"
    assert multi_tier_json_parse(text) == PROPOSALS


def test_prose_prefixed():
    text = "Here are the proposals you asked for:\n\n" + json.dumps(PROPOSALS)
    assert multi_tier_json_parse(text) == PROPOSALS


def test_single_object_normalized_to_list():
    assert multi_tier_json_parse(json.dumps(PROPOSALS[0])) == PROPOSALS


def test_truncated_returns_empty():
    text = json.dumps(PROPOSALS)[:-5]
    assert multi_tier_json_parse(text) == []


def test_garbage_returns_empty():
    assert multi_tier_json_parse("I could not generate proposals today.") == []


def test_empty_returns_empty():
    assert multi_tier_json_parse("") == []
    assert multi_tier_json_parse("   \n") == []


def test_tier3_does_not_succeed_on_bracket_inside_string():
    # The only brackets are inside a JSON string: slicing [ .. ] yields
    # "[1, 2" .. — not a list of objects, so it must not "succeed".
    text = '{"note": "ids are [1, 2] and [3]"}'
    result = multi_tier_json_parse(text)
    # tier 1 parses the dict and normalizes to a list; the point is tier 3
    # never returns the inner "[1, 2] and [3]" garbage
    assert result == [{"note": "ids are [1, 2] and [3]"}]


def test_tier3_rejects_list_of_scalars():
    assert multi_tier_json_parse("the ids are [1, 2, 3] ok") == []
