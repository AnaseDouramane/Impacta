from pathlib import Path

import impacta


def test_version_is_exposed() -> None:
    assert isinstance(impacta.__version__, str)
    assert impacta.__version__


def test_fixtures_dir_exists(fixtures_dir: Path) -> None:
    assert fixtures_dir.is_dir()
