"""JSON extraction, local repair and schema validation of model output."""

import pytest

from backend.engine.schemas import CritiqueOut, ReviewOut, SynthesisOut
from backend.llm.structured import extract_json_text, loads_lenient, parse_structured

GOOD = '{"points": [{"claim": "A", "severity": "high"}]}'


@pytest.mark.parametrize("text", [
    GOOD,
    f"```json\n{GOOD}\n```",
    f"Sure! Here is my critique:\n{GOOD}\nHope this helps.",
    f"<think>I should mention {{braces}} here</think>{GOOD}",
    '{"points": [{"claim": "A", "severity": "high",},],}',            # trailing commas
    '{"points": [{"claim": "A", "severity": "high"}',                  # truncated brackets
    "{points: [{claim: 'x'}]}".replace("'x'", '"A"'),                  # unquoted keys
    '{"points": [{"claim": "A", "severity": "high", "sources": None}]}',  # Python literal
    "// my answer\n" + GOOD,
])
def test_parse_variants(text):
    obj, err, _ = parse_structured(text, CritiqueOut)
    assert err is None, err
    assert obj.points[0].claim == "A"


def test_braces_inside_strings_do_not_break_extraction():
    text = 'Note {this}. {"ranking": ["X01"], "weak_evidence": ["X02 } tricky"]} trailing {junk}'
    assert extract_json_text(text).startswith('{"ranking"')


def test_repair_does_not_corrupt_valid_strings():
    text = '{"points": [{"claim": "None of the \\u201cbest\\u201d users, key: value", "severity": "low"}]}'
    obj, err, repaired = parse_structured(text, CritiqueOut)
    assert err is None and not repaired
    assert obj.points[0].claim.startswith("None of the")


def test_bare_list_is_wrapped():
    obj, err, _ = parse_structured('[{"claim": "A"}, {"claim": "B"}]', CritiqueOut)
    assert err is None and len(obj.points) == 2


def test_no_json_reports_error():
    obj, err, _ = parse_structured("I cannot answer in JSON.", CritiqueOut)
    assert obj is None and "no JSON" in err


def test_schema_error_is_described():
    obj, err, _ = parse_structured('{"verdict": "pursue"}', SynthesisOut)
    assert obj is None and "revised_proposal" in err


def test_lenient_enums_and_caps():
    obj, _, _ = parse_structured(
        '{"ranking": "X01, X02", "new_points": [{"claim": "a"}, {"claim": "b"}, {"claim": "c"}]}', ReviewOut
    )
    assert obj.ranking == ["X01", "X02"] and len(obj.new_points) == 2


def test_loads_lenient_reports_local_repair():
    data, err, repaired = loads_lenient('{"a": 1,}')
    assert data == {"a": 1} and err is None and repaired
