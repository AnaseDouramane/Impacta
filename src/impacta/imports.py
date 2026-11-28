"""Extract import statements from Python source code."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from impacta.log import event, get_logger

logger = get_logger("imports")


@dataclass(frozen=True)
class ImportStatement:
    """One import statement, as written in the source.

    ``import a.b`` gives ``module="a.b"`` and no names.
    ``from ..pkg import x, y`` gives ``module="pkg"``, ``names=("x", "y")`` and ``level=2``.
    """

    module: str
    names: tuple[str, ...] = ()
    level: int = 0
    lineno: int = 0
    type_checking: bool = False

    @property
    def is_relative(self) -> bool:
        return self.level > 0


def extract_imports(source: str, filename: str = "<source>") -> list[ImportStatement]:
    """Return every import statement in ``source``, in source order.

    Imports inside functions, classes, ``try`` and ``if`` blocks are included,
    since they run whenever that code runs. Imports under ``if TYPE_CHECKING:``
    are flagged, because they never run.
    """
    tree = ast.parse(source, filename=filename)
    collector = _ImportCollector()
    collector.visit(tree)
    return sorted(collector.imports, key=lambda statement: statement.lineno)


def absolute_module(
    statement: ImportStatement, current_module: str, *, is_package: bool = False
) -> str | None:
    """Return the absolute name of the module an import refers to.

    Relative imports are resolved against ``current_module``, the module that
    contains the statement. ``from .money import x`` inside ``shop.discounts``
    refers to ``shop.money``; inside the package ``shop`` itself (its
    ``__init__``) it refers to ``shop.money`` as well. Returns ``None`` when the
    import climbs above the top-level package.
    """
    if not statement.is_relative:
        return statement.module
    package_parts = current_module.split(".") if is_package else current_module.split(".")[:-1]
    climb = statement.level - 1
    if climb > len(package_parts) - 1 or not package_parts:
        return None
    base = package_parts[: len(package_parts) - climb]
    if statement.module:
        base = [*base, statement.module]
    return ".".join(base)


def parse_file(path: Path) -> list[ImportStatement]:
    """Extract imports from a file. Unreadable or invalid files yield no imports."""
    try:
        return extract_imports(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as exc:
        logger.warning(event("cannot parse file", path=path, error=type(exc).__name__))
        return []


class _ImportCollector(ast.NodeVisitor):
    def __init__(self) -> None:
        self.imports: list[ImportStatement] = []
        self._type_checking_depth = 0

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append(
                ImportStatement(
                    module=alias.name,
                    lineno=node.lineno,
                    type_checking=self._type_checking_depth > 0,
                )
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.imports.append(
            ImportStatement(
                module=node.module or "",
                names=tuple(alias.name for alias in node.names),
                level=node.level,
                lineno=node.lineno,
                type_checking=self._type_checking_depth > 0,
            )
        )

    def visit_If(self, node: ast.If) -> None:
        if _is_type_checking(node.test):
            self._type_checking_depth += 1
            for child in node.body:
                self.visit(child)
            self._type_checking_depth -= 1
            for child in node.orelse:
                self.visit(child)
        else:
            self.generic_visit(node)


def _is_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return test.attr == "TYPE_CHECKING"
    return False
