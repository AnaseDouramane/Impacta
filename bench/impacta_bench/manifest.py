"""The repositories the benchmark runs on."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "manifest.toml"


class ManifestError(ValueError):
    """Raised when the manifest is invalid."""


@dataclass(frozen=True)
class RepoSpec:
    """How to fetch, install and test one repository."""

    name: str
    url: str
    ref: str
    source_paths: tuple[str, ...] = ("src",)
    test_paths: tuple[str, ...] = ("tests",)
    install: tuple[str, ...] = ("pytest",)
    pytest_args: tuple[str, ...] = field(default_factory=tuple)
    python: str = "3.13"


def load_manifest(path: Path = MANIFEST_PATH) -> list[RepoSpec]:
    """Read and validate the manifest."""
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    specs = []
    for entry in data.get("repo", []):
        try:
            spec = RepoSpec(
                name=entry["name"],
                url=entry["url"],
                ref=entry["ref"],
                source_paths=tuple(entry.get("source-paths", ["src"])),
                test_paths=tuple(entry.get("test-paths", ["tests"])),
                install=tuple(entry.get("install", ["pytest"])),
                pytest_args=tuple(entry.get("pytest-args", [])),
                python=str(entry.get("python", "3.13")),
            )
        except KeyError as exc:
            raise ManifestError(f"{path}: repository entry is missing {exc}") from exc
        if len(spec.ref) != 40:
            raise ManifestError(f"{path}: {spec.name} must be pinned to a full commit sha")
        specs.append(spec)
    names = [spec.name for spec in specs]
    if len(names) != len(set(names)):
        raise ManifestError(f"{path}: repository names must be unique")
    return specs


def select_specs(specs: list[RepoSpec], names: list[str] | None) -> list[RepoSpec]:
    """Keep the requested repositories, in manifest order."""
    if not names:
        return specs
    unknown = set(names) - {spec.name for spec in specs}
    if unknown:
        raise ManifestError(f"unknown repositories: {', '.join(sorted(unknown))}")
    return [spec for spec in specs if spec.name in names]
