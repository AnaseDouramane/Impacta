"""The repositories the benchmark runs on."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

MANIFEST_PATH = Path(__file__).resolve().parent.parent / "manifest.toml"
KINDS = ("library", "application")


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
    kind: str = "library"  # a library others import, or an application people run
    timeout: int = 900  # seconds for one run of the suite; mutants can loop forever
    # Held out: never looked at while developing Impacta, only measured on, with the
    # code frozen first. Results on these are the honest estimate for unseen projects.
    held_out: bool = False
    # Large suites (minutes per run), measured on their own: never part of the
    # development or held-out sets, nor of "all".
    large: bool = False
    # Projects built on a framework (Django, FastAPI, asyncio): measured on their own.
    framework: bool = False
    # Where the project's own package is, in a repository of several (a monorepo).
    package_dir: str = "."
    extras: tuple[str, ...] = field(default_factory=tuple)
    # Why testmon is not run on this project, if it is not (it runs out of memory).
    skip_testmon: str = ""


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
                kind=str(entry.get("kind", "library")),
                timeout=int(entry.get("timeout", 900)),
                held_out=bool(entry.get("held-out", False)),
                large=bool(entry.get("large", False)),
                framework=bool(entry.get("framework", False)),
                package_dir=str(entry.get("package-dir", ".")),
                extras=tuple(entry.get("extras", [])),
                skip_testmon=str(entry.get("skip-testmon", "")),
            )
        except KeyError as exc:
            raise ManifestError(f"{path}: repository entry is missing {exc}") from exc
        if spec.timeout <= 0:
            raise ManifestError(f"{path}: {spec.name} timeout must be positive")
        if spec.kind not in KINDS:
            raise ManifestError(f"{path}: {spec.name} kind must be one of {', '.join(KINDS)}")
        if len(spec.ref) != 40:
            raise ManifestError(f"{path}: {spec.name} must be pinned to a full commit sha")
        specs.append(spec)
    names = [spec.name for spec in specs]
    if len(names) != len(set(names)):
        raise ManifestError(f"{path}: repository names must be unique")
    return specs


SETS = ("development", "held-out", "all", "large", "frameworks")


def select_specs(
    specs: list[RepoSpec], names: list[str] | None, which: str = "all"
) -> list[RepoSpec]:
    """Keep the requested repositories, in manifest order.

    Named repositories are kept whichever set they belong to; otherwise
    ``which`` picks the development set, the held-out set or both.
    """
    if which not in SETS:
        raise ManifestError(f"unknown set {which!r}: expected one of {', '.join(SETS)}")
    if not names:
        if which == "large":
            return [spec for spec in specs if spec.large]
        if which == "frameworks":
            return [spec for spec in specs if spec.framework]
        regular = [spec for spec in specs if not spec.large and not spec.framework]
        if which == "all":
            return regular
        return [spec for spec in regular if spec.held_out == (which == "held-out")]
    unknown = set(names) - {spec.name for spec in specs}
    if unknown:
        raise ManifestError(f"unknown repositories: {', '.join(sorted(unknown))}")
    return [spec for spec in specs if spec.name in names]
