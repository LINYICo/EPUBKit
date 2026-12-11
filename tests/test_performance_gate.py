from benchmarks.performance_gate import paired_statistics
from benchmarks.runtime_profile import tree_rss


def test_performance_gate_distinguishes_regression_and_small_sample() -> None:
    assert paired_statistics([100.0] * 7, [110.0] * 7)["timing_status"] == "exploratory"
    assert paired_statistics([100.0] * 30, [102.0] * 30)["timing_status"] == (
        "within_margin"
    )
    assert (
        paired_statistics([100.0] * 30, [110.0] * 30)["timing_status"] == "regression"
    )


def test_tree_rss_counts_descendants_only() -> None:
    rows = {1: (0, 10), 2: (1, 20), 3: (2, 30), 4: (0, 100), 5: (4, 50)}
    assert tree_rss(1, rows) == 60
    assert tree_rss(4, rows) == 150
    assert tree_rss(9, rows) == 0
