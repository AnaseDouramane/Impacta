"""Impacta: run only the tests your change affects."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("impacta")
except PackageNotFoundError:  # pragma: no cover - only when running from a raw checkout
    __version__ = "0.0.0"

__all__ = ["__version__"]
