"""Simple strategies to compare Impacta against."""

from __future__ import annotations

import hashlib
import random
from pathlib import PurePosixPath

from impacta.discovery import discover_test_files
from impacta_bench.env import RepoEnv
from impacta_bench.runner import GroundTruth, SelectionOutcome, evaluate
from impacta_bench.sampling import SampledCommit


def run_all(truth: GroundTruth) -> SelectionOutcome:
    """Run every test: always safe, never fast."""
    return evaluate("run-all", [], True, truth)


def filename_match(env: RepoEnv, commit: SampledCommit, truth: GroundTruth) -> SelectionOutcome:
    """Run the test files whose name mentions a changed module (``test_<module>.py``).

    A common manual heuristic and what many simple tools do.
    """
    stems = {PurePosixPath(path).stem for path in commit.source_files}
    stems.discard("__init__")
    selected = [
        str(test)
        for test in discover_test_files(env.root, env.spec.test_paths)
        if any(stem in test.stem for stem in stems)
    ]
    return evaluate("filename", selected, False, truth)


def random_same_size(size: int, truth: GroundTruth, key: str) -> SelectionOutcome:
    """Run as many tests as Impacta did, picked at random.

    If Impacta only did well because it runs many tests, this baseline does
    just as well.
    """
    seed = int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)
    tests = sorted(truth.suite.results)
    selected = random.Random(seed).sample(tests, min(size, len(tests)))
    return evaluate("random", selected, False, truth)
