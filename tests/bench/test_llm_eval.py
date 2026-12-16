import json

from impacta.llm.client import StaticClient
from impacta_bench.llm_eval import CaseResult, evaluate, format_results, load_cases


def _oracle_answers() -> list[str]:
    """What a perfect model would answer, for every case that reaches the model."""
    answers = []
    for case in load_cases():
        if case["name"] in ("data file read by name",):
            continue  # traced without the model
        answers.append(
            json.dumps(
                {
                    "extra_tests": [
                        {"nodeid": e, "reason": "depends on it"} for e in case["expected"]
                    ],
                    "confidence": 0.9,
                }
            )
        )
    return answers


def test_cases_are_well_formed() -> None:
    cases = load_cases()
    assert len(cases) >= 4
    assert all({"name", "setup", "change", "expected"} <= set(case) for case in cases)


def test_without_a_model_named_files_and_test_data_are_found() -> None:
    results = {r.name: r for r in evaluate(None)}
    assert results["data file read by name"].recall == 1.0
    assert results["template loaded by a computed name"].recall == 0.0
    # Test data no test names goes to the tests beside it.
    assert results["fixtures loaded with a glob"].recall == 1.0
    assert results["unused asset"].recall == 1.0


def test_a_perfect_model_reaches_full_recall() -> None:
    client = StaticClient(_oracle_answers())
    results = evaluate(client)
    assert [r.recall for r in results] == [1.0, 1.0, 1.0, 1.0]
    assert sum(r.needless for r in results) == 0


def test_format_results() -> None:
    text = format_results([CaseResult("a", ["t.py"], ["t.py"]), CaseResult("b", ["u.py"], [])])
    assert "| a | 100% | 0 |" in text
    assert "| **mean** | **50%** |" in text
