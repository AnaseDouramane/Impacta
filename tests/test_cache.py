import json
from pathlib import Path

import pytest

from impacta import imports
from impacta.cache import CACHE_VERSION, ImportCache
from impacta.config import load_config
from impacta.git import ChangedFile
from impacta.imports import ImportStatement
from impacta.select import select_tests


@pytest.fixture
def module(tmp_path: Path) -> Path:
    file = tmp_path / "mod.py"
    file.write_text("import os\nfrom .sibling import x\n")
    return file


def test_second_parse_is_a_hit(tmp_path: Path, module: Path) -> None:
    cache = ImportCache(tmp_path / "cache.json")
    first = cache.parse(module)
    second = cache.parse(module)
    assert (
        first
        == second
        == [
            ImportStatement("os", lineno=1),
            ImportStatement("sibling", names=("x",), level=1, lineno=2),
        ]
    )
    assert (cache.hits, cache.misses) == (1, 1)


def test_cache_survives_reload(
    tmp_path: Path, module: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache = ImportCache(tmp_path / "cache.json")
    expected = cache.parse(module)
    cache.save()

    def fail(*args: object, **kwargs: object) -> list[ImportStatement]:
        raise AssertionError("file should not be parsed again")

    monkeypatch.setattr(imports, "extract_imports", fail)
    reloaded = ImportCache(tmp_path / "cache.json")
    assert reloaded.parse(module) == expected
    assert reloaded.hits == 1


def test_changed_content_is_parsed_again(tmp_path: Path, module: Path) -> None:
    cache = ImportCache(tmp_path / "cache.json")
    cache.parse(module)
    module.write_text("import json\n", encoding="utf-8")
    assert cache.parse(module) == [ImportStatement("json", lineno=1)]
    assert cache.misses == 2


def test_unused_entries_are_pruned_on_save(tmp_path: Path, module: Path) -> None:
    path = tmp_path / "cache.json"
    cache = ImportCache(path)
    cache.parse(module)
    cache.save()
    module.write_text("import json\n", encoding="utf-8")
    fresh = ImportCache(path)
    fresh.parse(module)
    fresh.save()
    assert len(json.loads(path.read_text())["entries"]) == 1


@pytest.mark.parametrize(
    "content",
    ["not json", json.dumps({"version": CACHE_VERSION + 1, "entries": {}}), '{"version": 1}'],
)
def test_corrupt_or_old_cache_is_ignored(tmp_path: Path, module: Path, content: str) -> None:
    path = tmp_path / "cache.json"
    path.write_text(content)
    cache = ImportCache(path)
    assert cache.parse(module)[0].module == "os"
    assert cache.misses == 1


def test_syntax_errors_are_cached_as_empty(tmp_path: Path) -> None:
    broken = tmp_path / "broken.py"
    broken.write_text("def oops(:\n")
    cache = ImportCache(tmp_path / "cache.json")
    assert cache.parse(broken) == []
    assert cache.parse(broken) == []
    assert cache.hits == 1


def test_selection_writes_cache_in_store(sample_project: Path) -> None:
    config = load_config(sample_project)
    select_tests(config, [ChangedFile("src/shop/money.py", "modified")])
    cache_file = config.store_path / "imports.json"
    assert cache_file.is_file()
    reloaded = ImportCache(cache_file)
    reloaded.parse(sample_project / "src/shop/money.py")
    assert reloaded.hits == 1
