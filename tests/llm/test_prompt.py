import json
import re

from impacta.llm.prompt import EXAMPLES, SYSTEM, build_prompt
from impacta.llm.schema import parse_decision


def test_examples_are_valid_decisions() -> None:
    answers = re.findall(r"Answer:\n(\{.*?\})\n", EXAMPLES + "\n", flags=re.DOTALL)
    assert len(answers) == 2
    for answer in answers:
        parse_decision(answer)
        json.loads(answer)


def test_system_prompt_states_the_add_only_rule() -> None:
    assert "Only add tests" in SYSTEM
    assert '"extra_tests"' in SYSTEM


def test_build_prompt_puts_the_case_last() -> None:
    prompt = build_prompt("## Changed files\n### a.yaml (data)")
    assert prompt.startswith("Example 1")
    assert prompt.rstrip().endswith("Answer:")
    assert prompt.index("Now the real case.") > prompt.index("Example 2")
