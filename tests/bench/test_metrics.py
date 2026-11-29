import pytest

from impacta_bench.metrics import summarize


def _outcome(
    strategy: str, caught: bool, selected: int, seconds: float, full: bool = False
) -> dict[str, object]:
    return {
        "strategy": strategy,
        "caught": caught,
        "selected_tests": selected,
        "total_tests": 100,
        "selected_seconds": seconds,
        "total_seconds": 10.0,
        "full_suite": full,
    }


RECORDS = [
    {
        "status": "killed",
        "selections": [_outcome("impacta", True, 5, 0.5), _outcome("random", False, 5, 0.5)],
    },
    {
        "status": "killed",
        "selections": [_outcome("impacta", True, 15, 2.5), _outcome("random", True, 15, 1.0)],
    },
    {
        "status": "killed",
        "selections": [_outcome("impacta", False, 1, 0.1), _outcome("random", False, 1, 0.1)],
    },
    {
        "status": "killed",
        "selections": [
            _outcome("impacta", True, 100, 10.0, full=True),
            _outcome("random", True, 100, 10.0),
        ],
    },
    # Survivors and timeouts are excluded.
    {"status": "survived", "selections": [_outcome("impacta", False, 3, 0.3)]},
    {"status": "timeout", "selections": []},
]


def test_summary_per_strategy() -> None:
    impacta, random = summarize(RECORDS)
    assert impacta.strategy == "impacta"
    assert impacta.mutants == 4
    assert impacta.caught == 3
    assert impacta.missed == 1
    assert impacta.safety == 0.75
    assert impacta.mean_selection_ratio == pytest.approx((0.05 + 0.15 + 0.01 + 1.0) / 4)
    assert impacta.median_selection_ratio == pytest.approx(0.10)
    assert impacta.mean_time_ratio == pytest.approx((0.05 + 0.25 + 0.01 + 1.0) / 4)
    assert impacta.full_suite_rate == 0.25
    assert random.safety == 0.5


def test_empty_input() -> None:
    assert summarize([]) == []
