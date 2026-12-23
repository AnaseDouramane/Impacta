"""Logging setup: human-friendly output on stderr with key=value context."""

from __future__ import annotations

import logging
from typing import IO

ROOT_LOGGER = "impacta"
_HANDLER_NAME = "impacta-rich"


def level_for(verbosity: int, *, quiet: bool = False) -> int:
    """Map CLI verbosity flags to a logging level."""
    if quiet:
        return logging.ERROR
    if verbosity <= 0:
        return logging.WARNING
    if verbosity == 1:
        return logging.INFO
    return logging.DEBUG


def configure_logging(
    verbosity: int = 0, *, quiet: bool = False, stream: IO[str] | None = None
) -> logging.Logger:
    """Configure the ``impacta`` logger. Safe to call more than once."""
    # Not at the top: the coverage plugin imports this module before it starts
    # measuring, and what rich ran by then would be missing from rich's own map.
    from rich.console import Console
    from rich.logging import RichHandler

    level = level_for(verbosity, quiet=quiet)
    logger = logging.getLogger(ROOT_LOGGER)
    logger.setLevel(level)
    logger.propagate = False

    for handler in list(logger.handlers):
        if handler.get_name() == _HANDLER_NAME:
            logger.removeHandler(handler)

    console = Console(file=stream, stderr=stream is None, soft_wrap=True)
    handler = RichHandler(
        console=console,
        level=level,
        show_time=level <= logging.DEBUG,
        show_path=level <= logging.DEBUG,
        rich_tracebacks=True,
        markup=False,
    )
    handler.set_name(_HANDLER_NAME)
    logger.addHandler(handler)
    return logger


def get_logger(name: str) -> logging.Logger:
    """Return a child of the ``impacta`` logger, e.g. ``get_logger("graph")``."""
    return logging.getLogger(f"{ROOT_LOGGER}.{name}")


def event(message: str, **fields: object) -> str:
    """Format a log message with sorted ``key=value`` context.

    >>> event("map built", tests=42, files=7)
    'map built files=7 tests=42'
    """
    if not fields:
        return message
    context = " ".join(f"{key}={_render(value)}" for key, value in sorted(fields.items()))
    return f"{message} {context}"


def _render(value: object) -> str:
    text = str(value)
    return repr(text) if not text or any(char.isspace() for char in text) else text
