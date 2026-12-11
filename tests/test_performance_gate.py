import pytest

from benchmarks.performance_gate import (
    output_status,
    paired_statistics,
    verify_registration,
)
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


def test_output_gate_rejects_missing_or_unstable_digests() -> None:
    a, b = {"payload_sha256": "a" * 64}, {"payload_sha256": "b" * 64}
    assert output_status([(a, a), (a, a)]) == "equal"
    assert output_status([(a, b), (a, b)]) == "changed"
    assert output_status([(a, a), (b, b)]) == "unstable"
    assert output_status([({}, {})]) == "unverified"
    assert output_status([({"payload_sha256": None}, {"payload_sha256": None})]) == (
        "unverified"
    )


def test_tree_rss_deep_and_cyclic() -> None:
    rows = {number: (number - 1, 1) for number in range(1, 10_001)}
    rows[1] = (10_000, 1)
    assert tree_rss(1, rows) == 10_000


def test_registration_rejects_missing_entire_workload() -> None:
    registration = {"workloads": {"query": 30, "batch": 30}}
    query = {("query", index) for index in range(1, 31)}
    batch = {("batch", index) for index in range(1, 31)}
    verify_registration(query | batch, registration)
    with pytest.raises(ValueError, match="differ from registration"):
        verify_registration(query, registration)
    with pytest.raises(ValueError, match="differ from registration"):
        verify_registration((query | batch) - {("batch", 30)}, registration)
