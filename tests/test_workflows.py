from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).parents[1] / ".github" / "workflows"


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
