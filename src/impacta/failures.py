"""Shorten pytest failure reports to what an agent needs to fix the problem."""

from __future__ import annotations

import re

MAX_LINES = 20
MAX_CHARS = 1500
_LOCATION = re.compile(r"^\S+\.py:\d+: ")


def compact_failure(text: str) -> str:
    """Keep the failing source line, the ``E`` lines and the final location.

    A pytest traceback for one assertion often runs to dozens of lines of
    context; an agent needs the assertion, the values and where it happened.
    """
    lines = text.splitlines()
    error_lines = [i for i, line in enumerate(lines) if line.startswith("E ")]
    if not error_lines:
        tail = [line for line in lines if line.strip()][-MAX_LINES:]
        return _clip("\n".join(tail))
    first = error_lines[0]
    kept: list[str] = []
    source = next((lines[i] for i in range(first - 1, -1, -1) if lines[i].startswith(">")), None)
    if source:
        kept.append(source.rstrip())
    kept += [lines[i].rstrip() for i in error_lines[: MAX_LINES - 2]]
    location = next((line for line in reversed(lines) if _LOCATION.match(line)), None)
    if location:
        path, _, rest = location.rstrip().partition(":")
        # pytest prints OS paths; report them the same way on every platform.
        kept.append(f"{path.replace(chr(92), '/')}:{rest}")
    return _clip("\n".join(kept))


def _clip(text: str) -> str:
    return text if len(text) <= MAX_CHARS else text[: MAX_CHARS - 3] + "..."
