import shutil
import tomllib
from pathlib import Path

import pytest
import yaml

from impacta.config import load_config

EXAMPLES = Path(__file__).parents[1] / "examples"
WORKFLOWS = sorted((EXAMPLES / "github-actions").glob("*.yml"))


def test_every_example_is_listed_in_the_readme() -> None:
    readme = (EXAMPLES / "README.md").read_text(encoding="utf-8")
    for path in EXAMPLES.rglob("*"):
        if path.is_file() and path.name != "README.md":
            assert path.relative_to(EXAMPLES).as_posix() in readme, path


@pytest.mark.parametrize("workflow", WORKFLOWS, ids=lambda p: p.name)
def test_example_workflows_use_the_action(workflow: Path) -> None:
    data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
    steps = [step for job in data["jobs"].values() for step in job["steps"]]
    uses = [step.get("uses", "") for step in steps]
    assert any(u.startswith("AnaseDouramane/Impacta@") for u in uses)
    # Selection needs history: the checkout must not be shallow.
    checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout"))
    assert checkout["with"]["fetch-depth"] == 0


def test_example_workflow_inputs_exist_in_the_action() -> None:
    action = yaml.safe_load((EXAMPLES.parent / "action.yml").read_text(encoding="utf-8"))
    inputs = set(action["inputs"])
    for workflow in WORKFLOWS:
        data = yaml.safe_load(workflow.read_text(encoding="utf-8"))
        for job in data["jobs"].values():
            for step in job["steps"]:
                if step.get("uses", "").startswith("AnaseDouramane/Impacta@"):
                    assert set(step.get("with", {})) <= inputs, workflow.name


def test_example_pyproject_is_a_valid_config(tmp_path: Path) -> None:
    shutil.copy(EXAMPLES / "pyproject.toml", tmp_path / "pyproject.toml")
    config = load_config(tmp_path)
    expected = tomllib.loads((EXAMPLES / "pyproject.toml").read_text(encoding="utf-8"))
    assert list(config.source_paths) == expected["tool"]["impacta"]["source-paths"]
    assert config.always_run == ("tests/test_smoke.py",)
    assert config.llm.enabled is False


def test_pre_push_hook_is_a_shell_script() -> None:
    hook = EXAMPLES / "hooks" / "pre-push"
    assert hook.read_text(encoding="utf-8").startswith("#!/bin/sh")
