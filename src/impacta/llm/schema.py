"""The only shape of answer Impacta accepts from a model."""

from __future__ import annotations

import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

_FENCE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


class DecisionError(ValueError):
    """Raised when a model's answer is not a valid decision."""


class ExtraTest(BaseModel):
    """A test the model wants to add, and why."""

    model_config = ConfigDict(extra="ignore")

    nodeid: str = Field(min_length=1, description="A test file or a test node id.")
    reason: str = Field(min_length=1, max_length=300)


class Decision(BaseModel):
    """Tests to add to the selection. There is deliberately no way to remove one."""

    model_config = ConfigDict(extra="ignore")

    extra_tests: list[ExtraTest] = Field(default_factory=list, max_length=50)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


def parse_decision(text: str) -> Decision:
    """Read a decision from a model's answer.

    Accepts bare JSON or JSON inside a fenced code block, possibly surrounded
    by prose, since models do not always follow the format exactly.
    """
    candidates = [match.group(1) for match in _FENCE.finditer(text)]
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        candidates.append(text[start : end + 1])
    errors: list[str] = []
    for candidate in candidates:
        try:
            return Decision.model_validate(json.loads(candidate))
        except (ValueError, ValidationError) as exc:
            errors.append(str(exc).splitlines()[0])
    raise DecisionError(f"no valid decision in answer: {'; '.join(errors) or 'no JSON found'}")
