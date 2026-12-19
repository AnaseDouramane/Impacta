"""How Impacta scales: a generated project with as many tests as asked for.

The project has ``tests // 100`` modules of 20 functions each and test files
of 500 tests; each test calls a few functions from a couple of modules, so
the map holds realistic amounts of coverage. Measured, in order:

1. the whole suite with plain pytest;
2. the first ``pytest --impacta``, which records the map;
3. a run with no change (the cost of checking, and of starting pytest);
4. a run after a one-line edit inside a function.

Each measurement is the wall time of a separate pytest process, and the peak
memory of that process.
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

FUNCTIONS = 20
TESTS_PER_FILE = 500


def generate(root: Path, tests: int, seed: int = 0) -> None:
    rng = random.Random(seed)
    modules = max(tests // 100, 2)
    package = root / "src" / "big"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    for m in range(modules):
        body = "\n\n".join(
            f"def f{j}(x):\n    y = x + {j}\n"
            "    if y % 3 == 0:\n        return y * 2\n    return y - 1"
            for j in range(FUNCTIONS)
        )
        (package / f"m{m}.py").write_text(body + "\n")
    test_dir = root / "tests"
    test_dir.mkdir()
    for start in range(0, tests, TESTS_PER_FILE):
        lines = ["import big"]
        used = sorted({rng.randrange(modules) for _ in range(3)})
        lines += [f"from big import m{m}" for m in used]
        for t in range(start, min(start + TESTS_PER_FILE, tests)):
            calls = [f"m{rng.choice(used)}.f{rng.randrange(FUNCTIONS)}({t})" for _ in range(2)]
            lines.append(f"\n\ndef test_{t}():\n    assert ({' + '.join(calls)}) is not None")
        (test_dir / f"test_{start // TESTS_PER_FILE}.py").write_text("\n".join(lines) + "\n")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "big"\nversion = "0"\n\n'
        '[tool.pytest.ini_options]\ntestpaths = ["tests"]\npythonpath = ["src"]\n'
    )
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)


def _children_peak_kb() -> int:
    """The largest memory any finished child process used so far (0 on Windows)."""
    try:
        import resource
    except ImportError:  # Windows
        return 0
    return int(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)


def _timed(root: Path, *args: str) -> dict[str, Any]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("IMPACTA_")}
    started = time.perf_counter()
    before = _children_peak_kb()
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *args],
        cwd=root,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    peak = _children_peak_kb()
    lines = [line for line in done.stdout.splitlines() if line.strip()]
    return {
        "seconds": round(time.perf_counter() - started, 2),
        "exit": done.returncode,
        "peak_mb": round(max(peak, before) / 1024),  # the largest child so far
        "summary": lines[-1] if lines else "",
        "impacta": [line for line in lines if line.startswith("impacta:")][:2],
    }


def run_stress(root: Path, tests: int) -> dict[str, Any]:
    generate(root, tests)
    result: dict[str, Any] = {"tests": tests}
    result["plain"] = _timed(root)
    result["first"] = _timed(root, "--impacta")
    result["map_mb"] = round((root / ".impacta" / "map.sqlite").stat().st_size / 1e6, 1)
    result["no_change"] = _timed(root, "--impacta")
    # A line every call of a function runs: the tests calling it, and only them.
    called = re.search(r"m(\d+)\.f(\d+)\(", (root / "tests" / "test_0.py").read_text())
    assert called is not None
    m, f = called.groups()
    module = root / "src" / "big" / f"m{m}.py"
    module.write_text(module.read_text().replace(f"y = x + {f}\n", f"y = x + {f} + 0\n", 1))
    result["one_edit"] = _timed(root, "--impacta")
    return result


if __name__ == "__main__":
    import tempfile

    count = int(sys.argv[1]) if len(sys.argv) > 1 else 10_000
    with tempfile.TemporaryDirectory(prefix="impacta-stress-") as tmp:
        print(json.dumps(run_stress(Path(tmp), count), indent=2))
