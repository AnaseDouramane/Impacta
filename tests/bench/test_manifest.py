from pathlib import Path

import pytest

from impacta_bench.manifest import ManifestError, load_manifest, select_specs


def test_bundled_manifest_is_valid() -> None:
    specs = load_manifest()
    names = [spec.name for spec in specs]
    assert names[:3] == ["itsdangerous", "humanize", "click"]
    assert {"marshmallow", "more-itertools", "flask"} <= set(names)
    kinds = {spec.name: spec.kind for spec in specs}
    assert kinds["sqlite-utils"] == kinds["llm"] == "application"
    assert all(len(spec.ref) == 40 for spec in specs)
    humanize = specs[1]
    assert "--ignore=tests/test_benchmarks.py" in humanize.pytest_args


def test_unpinned_refs_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "manifest.toml"
    path.write_text('[[repo]]\nname = "x"\nurl = "u"\nref = "main"\n')
    with pytest.raises(ManifestError, match="pinned"):
        load_manifest(path)


def test_missing_fields_are_reported(tmp_path: Path) -> None:
    path = tmp_path / "manifest.toml"
    path.write_text('[[repo]]\nname = "x"\n')
    with pytest.raises(ManifestError, match="missing"):
        load_manifest(path)


def test_select_specs() -> None:
    specs = load_manifest()
    assert [s.name for s in select_specs(specs, ["click", "itsdangerous"])] == [
        "itsdangerous",
        "click",
    ]
    assert select_specs(specs, None) == specs
    with pytest.raises(ManifestError, match="unknown"):
        select_specs(specs, ["nope"])


def test_kinds_are_validated(tmp_path: Path) -> None:
    path = tmp_path / "manifest.toml"
    sha = "a" * 40
    path.write_text(f'[[repo]]\nname = "x"\nurl = "u"\nref = "{sha}"\n')
    assert load_manifest(path)[0].kind == "library"
    path.write_text(f'[[repo]]\nname = "x"\nurl = "u"\nref = "{sha}"\nkind = "app"\n')
    with pytest.raises(ManifestError, match="kind"):
        load_manifest(path)


def test_timeout_defaults_and_validation(tmp_path: Path) -> None:
    path = tmp_path / "manifest.toml"
    sha = "a" * 40
    path.write_text(f'[[repo]]\nname = "x"\nurl = "u"\nref = "{sha}"\n')
    assert load_manifest(path)[0].timeout == 900
    path.write_text(f'[[repo]]\nname = "x"\nurl = "u"\nref = "{sha}"\ntimeout = 0\n')
    with pytest.raises(ManifestError, match="timeout"):
        load_manifest(path)
