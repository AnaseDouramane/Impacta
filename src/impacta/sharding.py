"""Split tests across parallel CI jobs so the jobs finish at about the same time."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from statistics import median

from impacta.ordering import UNKNOWN, LastRun
from impacta.results import TestResult


def shard(
    nodeids: Sequence[str], results: Mapping[str, TestResult], index: int, total: int
) -> list[str]:
    """The node ids for shard ``index`` (1-based) of ``total``.

    Longest-processing-time-first: tests sorted from slowest to fastest, each
    given to the shard with the least work so far. Durations come from earlier
    runs; unknown ones count as the median. Every shard computes the same
    split, so the shards never overlap and together cover every test.
    """
    if total < 1 or not 1 <= index <= total:
        raise ValueError(f"shard {index} of {total} does not exist")
    known = [r.duration for r in results.values()]
    default = median(known) if known else 1.0

    last = LastRun(results)

    def cost(nodeid: str) -> float:
        group, seconds = last.summarize(nodeid)
        return default if group == UNKNOWN else seconds

    loads = [0.0] * total
    assigned: list[list[str]] = [[] for _ in range(total)]
    for nodeid in sorted(nodeids, key=lambda n: (-cost(n), n)):
        target = min(range(total), key=lambda i: (loads[i], i))
        assigned[target].append(nodeid)
        loads[target] += cost(nodeid)
    order = {nodeid: position for position, nodeid in enumerate(nodeids)}
    return sorted(assigned[index - 1], key=order.__getitem__)
