"""Measure how well a model finds the tests behind changes Impacta cannot trace.

Each case starts from the sample project, commits some setup files, then
changes non-Python files. The expected tests are the ones that really depend
on the change. Run with a real model:

    python -m impacta_bench llm-eval --provider openrouter --model <model>
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from impacta.config import load_config
from impacta.engine import select
from impacta.llm.client import LLMClient

CASES_PATH = Path(__file__).resolve().parent.parent / "llm_eval" / "cases.json"
SAMPLE_PROJECT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "sample_project"


@dataclass
class CaseResult:
    name: str
    expected: list[str]
    selected: list[str]
    added_by_model: list[str] = field(default_factory=list)
    error: str | None = None

    def covered(self, expected: str) -> bool:
        return any(
            expected == s or expected.startswith(f"{s}::") or s.startswith(f"{expected}::")
            for s in self.selected
        )

    @property
    def recall(self) -> float:
        if not self.expected:
            return 1.0
        return sum(self.covered(e) for e in self.expected) / len(self.expected)

    @property
    def needless(self) -> int:
        """Tests the model added that the case did not need."""
        return sum(
            1
            for added in self.added_by_model
            if not any(added == e or e.startswith(f"{added}::") for e in self.expected)
        )


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return cases


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def run_case(case: dict[str, Any], client: LLMClient | None) -> CaseResult:
    with tempfile.TemporaryDirectory(prefix="impacta-llm-eval-") as tmp:
        root = Path(tmp) / "project"
        shutil.copytree(SAMPLE_PROJECT, root, ignore=shutil.ignore_patterns("__pycache__"))
        for path, content in case["setup"].items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(content, encoding="utf-8")
        _git(root, "init", "-q")
        _git(root, "-c", "user.name=eval", "-c", "user.email=eval@example.com", "add", "-A")
        _git(
            root,
            "-c",
            "user.name=eval",
            "-c",
            "user.email=eval@example.com",
            "commit",
            "-qm",
            "setup",
        )
        for path, content in case["change"].items():
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(content, encoding="utf-8")
        selection = select(load_config(root), use_map=False, llm=client)
    llm = selection.llm or {}
    added = llm.get("added") or {}
    error = llm.get("error")
    return CaseResult(
        name=case["name"],
        expected=list(case["expected"]),
        selected=selection.nodeids,
        added_by_model=list(added) if isinstance(added, dict) else [],
        error=error if isinstance(error, str) else None,
    )


def evaluate(
    client: LLMClient | None, cases: list[dict[str, Any]] | None = None
) -> list[CaseResult]:
    return [run_case(case, client) for case in cases or load_cases()]


def format_results(results: list[CaseResult]) -> str:
    lines = ["| Case | Recall | Needless tests | Error |", "| --- | ---: | ---: | --- |"]
    for r in results:
        lines.append(f"| {r.name} | {r.recall:.0%} | {r.needless} | {r.error or ''} |")
    recall = sum(r.recall for r in results) / len(results) if results else 0.0
    lines.append(f"| **mean** | **{recall:.0%}** | {sum(r.needless for r in results)} | |")
    return "\n".join(lines)
