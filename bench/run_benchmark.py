"""Run the benchmark without installing it: ``uv run python bench/run_benchmark.py run``."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from impacta_bench.cli import main

raise SystemExit(main())
