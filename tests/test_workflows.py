import re
from collections.abc import Iterator
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _load(name: str) -> dict[str, object]:
    data: dict[str, object] = yaml.safe_load((WORKFLOWS / name).read_text())
    return data


def test_release_uses_trusted_publishing() -> None:
    release = _load("release.yml")
    jobs = release["jobs"]
    assert isinstance(jobs, dict)
    publish = jobs["publish"]
    assert publish["permissions"] == {"id-token": "write"}
    assert publish["environment"]["name"] == "pypi"
    steps = " ".join(str(step.get("uses", "")) for step in publish["steps"])
    assert "pypa/gh-action-pypi-publish" in steps
    # No token anywhere: trusted publishing only.
    assert "password" not in (WORKFLOWS / "release.yml").read_text()


def test_release_runs_on_version_tags_only() -> None:
    # PyYAML reads the "on" key as True.
    triggers = _load("release.yml")[True]
    assert triggers == {"push": {"tags": ["v*"]}}


def _steps() -> Iterator[tuple[str, dict[str, object]]]:
    """Every step of the workflows and of the action, with the file it is in."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
            for step in job["steps"]:
                yield path.name, step
    action = yaml.safe_load((ROOT / "action.yml").read_text(encoding="utf-8"))
    for step in action["runs"]["steps"]:
        yield "action.yml", step


# Still named by a tag: no workflow has run them yet. To pin before the first
# release, and before the site is published.
NOT_PINNED_YET = {
    ("docs.yml", "actions/deploy-pages@v5"),
    ("release.yml", "pypa/gh-action-pypi-publish@release/v1"),
}


def test_actions_of_others_are_pinned_to_a_commit() -> None:
    """A tag can be moved to other code; a commit cannot."""
    loose = {
        (name, str(step["uses"]))
        for name, step in _steps()
        if "uses" in step and not str(step["uses"]).startswith("./")
        if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", str(step["uses"]))
    }
    assert loose == NOT_PINNED_YET


def test_scripts_do_not_contain_expressions_a_person_can_set() -> None:
    """A value pasted into a script could run a command; it must come as a variable."""
    from_outside = re.compile(r"\$\{\{[^}]*\b(inputs|github\.(event|head_ref|ref_name))\b")
    for name, step in _steps():
        assert not from_outside.search(str(step.get("run", ""))), (name, step)


def test_a_release_is_built_without_a_cache() -> None:
    """What another workflow left in the cache must not end up in a package."""
    for name, step in _steps():
        if name == "release.yml" and str(step.get("uses", "")).startswith("astral-sh/setup-uv@"):
            assert step["with"] == {"enable-cache": False}
        assert name != "release.yml" or "actions/cache" not in str(step.get("uses", ""))
