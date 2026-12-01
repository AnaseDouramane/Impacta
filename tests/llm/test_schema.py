import pytest

from impacta.llm.schema import Decision, DecisionError, ExtraTest, parse_decision


def test_bare_json() -> None:
    decision = parse_decision(
        '{"extra_tests": [{"nodeid": "tests/test_a.py", "reason": "reads the yaml"}],'
        ' "confidence": 0.8}'
    )
    assert decision == Decision(
        extra_tests=[ExtraTest(nodeid="tests/test_a.py", reason="reads the yaml")], confidence=0.8
    )


def test_fenced_json_with_prose() -> None:
    text = 'Here you go:\n```json\n{"extra_tests": [], "confidence": 0.2}\n```\nDone.'
    assert parse_decision(text) == Decision(extra_tests=[], confidence=0.2)


def test_unknown_fields_are_ignored() -> None:
    decision = parse_decision(
        '{"extra_tests": [], "remove_tests": ["tests/x.py"], "confidence": 1}'
    )
    assert decision.extra_tests == []
    assert not hasattr(decision, "remove_tests")


@pytest.mark.parametrize(
    "text",
    [
        "no json here",
        '{"extra_tests": "not a list"}',
        '{"extra_tests": [{"nodeid": "", "reason": "x"}]}',
        '{"extra_tests": [], "confidence": 3}',
    ],
)
def test_invalid_answers_raise(text: str) -> None:
    with pytest.raises(DecisionError):
        parse_decision(text)
