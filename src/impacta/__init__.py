"""Impacta: run only the tests your change affects."""

from __future__ import annotations

__all__ = ["__version__"]


def __getattr__(name: str) -> str:
    # Read on first use: looking it up scans the installed packages, and every
    # pytest run of a project with Impacta installed imports this package.
    if name == "__version__":
        from importlib.metadata import PackageNotFoundError, version

        try:
            found = version("impacta")
        except PackageNotFoundError:  # pragma: no cover - only from a raw checkout
            found = "0.0.0"
        globals()["__version__"] = found
        return found
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
