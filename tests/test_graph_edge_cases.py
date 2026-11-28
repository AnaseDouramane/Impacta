"""Import patterns that are easy to get wrong."""

import textwrap
from pathlib import Path

import pytest

from impacta.config import load_config
from impacta.discovery import discover_modules
from impacta.git import ChangedFile
from impacta.graph import DependencyGraph
from impacta.select import select_tests


def _project(root: Path, files: dict[str, str]) -> Path:
    (root / "pyproject.toml").write_text('[project]\nname = "demo"\n')
    for path, source in files.items():
        file = root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(textwrap.dedent(source))
    return root


def _graph(root: Path) -> DependencyGraph:
    return DependencyGraph.build(root, discover_modules(root, ["src"]))


def test_circular_imports(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/a.py": "from app import b\n",
            "src/app/b.py": "from app import a\n",
            "tests/test_b.py": "from app.b import *\n",
        },
    )
    graph = _graph(root)
    assert graph.imports_of("app.a") == {"app.b"}
    assert graph.imports_of("app.b") == {"app.a"}
    selection = select_tests(load_config(root), [ChangedFile("src/app/a.py", "modified")])
    assert selection.paths == ["tests/test_b.py"]


def test_try_except_imports_depend_on_both_branches(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/fast.py": "",
            "src/app/slow.py": "",
            "src/app/codec.py": """
                try:
                    from app import fast as impl
                except ImportError:
                    from app import slow as impl
            """,
        },
    )
    assert _graph(root).imports_of("app.codec") == {"app.fast", "app.slow"}


def test_imports_inside_functions_are_dependencies(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/heavy.py": "",
            "src/app/lazy.py": """
                def load():
                    from app import heavy
                    return heavy
            """,
        },
    )
    assert _graph(root).imports_of("app.lazy") == {"app.heavy"}


@pytest.mark.parametrize(
    "guard",
    [
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:",
        "import typing\nif typing.TYPE_CHECKING:",
    ],
)
def test_type_checking_imports_are_not_runtime_edges(tmp_path: Path, guard: str) -> None:
    root = _project(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/models.py": "",
            "src/app/service.py": f"{guard}\n    from app.models import Model\n",
            "tests/test_service.py": "from app.service import *\n",
        },
    )
    graph = _graph(root)
    assert graph.imports_of("app.service") == set()
    assert graph.type_checking_imports["app.service"] == {"app.models"}
    selection = select_tests(load_config(root), [ChangedFile("src/app/models.py", "modified")])
    assert selection.paths == []


def test_else_branch_of_type_checking_is_runtime(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/models.py": "",
            "src/app/compat.py": "",
            "src/app/service.py": """
                from typing import TYPE_CHECKING
                if TYPE_CHECKING:
                    from app.models import Model
                else:
                    from app.compat import Model
            """,
        },
    )
    graph = _graph(root)
    assert graph.imports_of("app.service") == {"app.compat"}
    assert graph.type_checking_imports["app.service"] == {"app.models"}


def test_negated_type_checking_guard_is_runtime(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/models.py": "",
            "src/app/service.py": """
                from typing import TYPE_CHECKING
                if not TYPE_CHECKING:
                    from app import models
            """,
        },
    )
    assert _graph(root).imports_of("app.service") == {"app.models"}


def test_module_imported_both_ways_counts_as_runtime(tmp_path: Path) -> None:
    root = _project(
        tmp_path,
        {
            "src/app/__init__.py": "",
            "src/app/models.py": "",
            "src/app/service.py": """
                from typing import TYPE_CHECKING
                from app import models
                if TYPE_CHECKING:
                    from app.models import Model
            """,
        },
    )
    graph = _graph(root)
    assert graph.imports_of("app.service") == {"app.models"}
    assert graph.type_checking_imports["app.service"] == set()
