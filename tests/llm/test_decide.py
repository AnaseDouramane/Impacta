import json

from helpers import GitRepo, sample_repo_with_map
from impacta.config import load_config
from impacta.engine import select
from impacta.llm.client import LLMError, StaticClient
from impacta.llm.context import LLMContext
from impacta.llm.decide import ask_for_tests

CONTEXT = LLMContext(
    text="case",
    test_files=["tests/test_a.py", "tests/test_b.py"],
    test_ids=["tests/test_a.py::test_one", "tests/test_b.py::test_two"],
)


def _answer(*tests: tuple[str, str], confidence: float = 0.7) -> str:
    return json.dumps(
        {
            "extra_tests": [{"nodeid": n, "reason": r} for n, r in tests],
            "confidence": confidence,
        }
    )


def test_valid_tests_are_added() -> None:
    client = StaticClient(
        _answer(("tests/test_a.py::test_one", "reads it"), ("tests/test_b.py", "also"))
    )
    outcome = ask_for_tests(client, CONTEXT, set())
    assert outcome.added == {"tests/test_a.py::test_one": "reads it", "tests/test_b.py": "also"}
    assert outcome.confidence == 0.7
    assert outcome.error is None


def test_invented_tests_are_rejected() -> None:
    client = StaticClient(_answer(("tests/test_zzz.py", "made up"), ("tests/test_a.py::nope", "x")))
    outcome = ask_for_tests(client, CONTEXT, set())
    assert outcome.added == {}
    assert outcome.rejected == ["tests/test_zzz.py", "tests/test_a.py::nope"]


def test_parametrized_ids_are_accepted() -> None:
    client = StaticClient(_answer(("tests/test_a.py::test_one[case-1]", "param")))
    assert list(ask_for_tests(client, CONTEXT, set()).added) == [
        "tests/test_a.py::test_one[case-1]"
    ]


def test_already_selected_tests_are_not_repeated() -> None:
    client = StaticClient(_answer(("tests/test_a.py::test_one", "dup")))
    assert ask_for_tests(client, CONTEXT, {"tests/test_a.py"}).added == {}


def test_bad_answers_and_errors_never_raise() -> None:
    assert ask_for_tests(StaticClient("not json"), CONTEXT, set()).error

    class Failing(StaticClient):
        def complete(self, system: str, prompt: str, *, max_tokens: int = 1024):  # type: ignore[no-untyped-def]
            raise LLMError("timeout")

    assert ask_for_tests(Failing(""), CONTEXT, set()).error == "timeout"


def test_engine_asks_only_about_untraced_changes(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    edit = repo.root / "src/shop/data/tax_rates.json"
    edit.write_text('{"IT": 22, "FR": 20, "DE": 21}\n')
    client = StaticClient(_answer(("tests/test_cart.py", "unused")))
    selection = select(load_config(repo.root), llm=client)
    # The JSON file is traced through shop.config, so the model is never asked.
    assert client.prompts == []
    assert selection.llm is None


def test_engine_adds_model_tests_for_untraced_changes(git_repo: GitRepo) -> None:
    repo = sample_repo_with_map(git_repo)
    repo.write("src/shop/data/currencies.yaml", "EUR: 1\n")
    client = StaticClient(
        _answer(("tests/test_money.py::test_format_price", "formats prices with a currency"))
    )
    selection = select(load_config(repo.root), llm=client)
    assert selection.nodeids == ["tests/test_money.py::test_format_price"]
    assert selection.explain("tests/test_money.py::test_format_price") == (
        "model: formats prices with a currency",
    )
    assert selection.llm is not None
    assert selection.llm["asked_about"] == ["src/shop/data/currencies.yaml"]
    ((_system, prompt),) = client.prompts
    assert "currencies.yaml" in prompt
