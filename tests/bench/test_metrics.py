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


def test_wilson_interval() -> None:
    from impacta_bench.metrics import wilson

    low, high = wilson(0, 141)
    assert low == 0.0
    # Close to the rule of three (3/n) for no events.
    assert high == pytest.approx(0.0265, abs=0.001)
    low, high = wilson(5, 10)
    assert low < 0.5 < high
    assert wilson(0, 0) == (0.0, 1.0)


def test_cluster_bootstrap_draws_whole_commits() -> None:
    from impacta_bench.metrics import cluster_bootstrap

    assert cluster_bootstrap([]) == (0.0, 0.0)
    assert cluster_bootstrap([[0.2, 0.2], [0.2]]) == pytest.approx((0.2, 0.2))
    low, high = cluster_bootstrap([[0.0] * 10, [1.0] * 10], seed="x")
    # Two commits: the mean is all or nothing, so the interval spans both.
    assert low == 0.0
    assert high == 1.0


def test_intervals_and_first_failure_in_the_summary() -> None:
    records = [
        {
            "status": "killed",
            "repo": "r",
            "commit": "c1",
            "selections": [{**_outcome("impacta", True, 10, 1.0), "first_failure_seconds": 0.5}],
        },
        {
            "status": "killed",
            "repo": "r",
            "commit": "c2",
            "selections": [{**_outcome("impacta", True, 30, 3.0), "first_failure_seconds": 1.5}],
        },
    ]
    (impacta,) = summarize(records)
    assert impacta.miss_rate_ci[0] == 0.0
    assert 0.1 <= impacta.mean_selection_ci[0] <= impacta.mean_selection_ci[1] <= 0.3
    assert impacta.median_first_failure_ratio == pytest.approx(0.1)
