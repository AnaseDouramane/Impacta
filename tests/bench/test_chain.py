"""The history benchmark stops when what it measures would mean nothing."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from impacta.results import CoverageRunError
from impacta_bench import chain
from impacta_bench.env import BenchError


def test_a_project_without_a_map_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from impacta import coverage, languages, recording

    spec = SimpleNamespace(name="proj", test_paths=("tests",), pytest_args=(), timeout=10)
    env = SimpleNamespace(spec=spec, python="python")
    limits: list[float] = []

    def run(*_: object, timeout: float, **__: object) -> SimpleNamespace:
        limits.append(timeout)
        return SimpleNamespace(results={}, collection=None)

    config = SimpleNamespace(store_path=tmp_path, language="python")
    monkeypatch.setattr(chain, "bench_config", lambda _: config)
    monkeypatch.setattr(coverage, "run_with_coverage", run)
    monkeypatch.setattr(recording, "start_build", lambda _: None)
    monkeypatch.setattr(
        languages, "language_for", lambda _: SimpleNamespace(read_coverage=lambda *_: None)
    )
    kept = recording.Recorded("kept", "an installed copy")
    monkeypatch.setattr(recording, "finish_run", lambda *_, **__: kept)
    with pytest.raises(BenchError, match="recorded no map: an installed copy"):
        chain._record_full(env)  # type: ignore[arg-type]
    assert limits == [30]


@pytest.mark.parametrize(("error", "stops"), [("test run timed out after 30s", True), ("x", False)])
def test_a_run_that_hangs_is_not_a_skipped_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: str, stops: bool
) -> None:
    def update(_: object) -> None:
        raise CoverageRunError(error)

    commit = SimpleNamespace(sha="b" * 40, parent="a" * 40)
    spec = SimpleNamespace(name="proj", skip_testmon="", ref="b")
    ok = SimpleNamespace(ok=True)
    monkeypatch.setattr(chain, "prepare", lambda *_: SimpleNamespace(root=tmp_path, spec=spec))
    monkeypatch.setattr(chain, "_history", lambda *_: [commit])
    monkeypatch.setattr(chain, "checkout", lambda *_: None)
    monkeypatch.setattr(chain, "_record_full", lambda _: {})
    monkeypatch.setattr(chain, "run_suite", lambda _: None)
    monkeypatch.setattr(chain, "build_testmon", lambda _: ok)
    monkeypatch.setattr(chain, "build_incremental", lambda _: ok)
    monkeypatch.setattr(chain, "_update", update)
    monkeypatch.setattr(chain, "_drift", lambda _: {})
    if stops:
        with pytest.raises(BenchError, match="timed out"):
            chain.run_chain(spec, tmp_path, tmp_path, 1, 0, 0, log=lambda _: None)  # type: ignore[arg-type]
    else:
        path = chain.run_chain(spec, tmp_path, tmp_path, 1, 0, 0, log=lambda _: None)  # type: ignore[arg-type]
        assert '"skipped"' in path.read_text()
