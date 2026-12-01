"""Ask the model which tests to add, and keep only answers that are safe to use."""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

from impacta.llm.client import Completion, LLMClient, LLMError
from impacta.llm.context import LLMContext
from impacta.llm.prompt import SYSTEM, build_prompt
from impacta.llm.schema import DecisionError, parse_decision


@dataclass
class LLMOutcome:
    """What the model added, what was refused, and the call it took."""

    added: dict[str, str] = field(default_factory=dict)  # node id -> reason
    rejected: list[str] = field(default_factory=list)
    confidence: float | None = None
    completion: Completion | None = None
    error: str | None = None


def ask_for_tests(
    client: LLMClient, context: LLMContext, already_selected: Collection[str]
) -> LLMOutcome:
    """Ask the model for extra tests. Never raises: problems end up in ``error``.

    The answer can only add tests, and only tests that exist: ids the model
    invents are rejected, and tests already selected are left as they are.
    """
    outcome = LLMOutcome()
    try:
        outcome.completion = client.complete(SYSTEM, build_prompt(context.text), max_tokens=800)
        decision = parse_decision(outcome.completion.text)
    except (LLMError, DecisionError) as exc:
        outcome.error = str(exc)
        return outcome
    outcome.confidence = decision.confidence
    known_files = set(context.test_files)
    known_ids = set(context.test_ids)
    for item in decision.extra_tests:
        nodeid = item.nodeid.strip()
        function = nodeid.split("[", 1)[0]
        if nodeid not in known_files and function not in known_ids:
            outcome.rejected.append(nodeid)
            continue
        if nodeid in already_selected or nodeid.split("::", 1)[0] in already_selected:
            continue
        outcome.added.setdefault(nodeid, item.reason.strip())
    return outcome
