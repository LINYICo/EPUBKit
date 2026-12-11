import json
from copy import deepcopy
from hashlib import sha256

import pytest

from benchmarks.performance_gate import (
    output_status,
    paired_statistics,
    verify_bound_report,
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


def test_formal_gate_binds_metadata_and_raw_output() -> None:
    registration = {
        "format": 2,
        "workloads": {"query": 30},
        "margin_pct": 5.0,
        "commits": {"baseline": "a" * 40, "current": "b" * 40},
        "python": "3.15.3",
        "platform": "Linux",
        "dependencies": {"pydantic": "2.14.4"},
        "original_affinity": [1, 2],
        "selected_cpu": 1,
        "fixture_sha256": {"book.epub": "c" * 64},
        "repetitions": 30,
        "chapter_count": 250,
        "cache_policy": "isolated",
    }
    raw = json.dumps(registration).encode()
    value = {"payload_sha256": "d" * 64, "raw_payload_sha256": "e" * 64, "wall_ns": 100}
    report: dict = {
        **registration,
        "registration_sha256": sha256(raw).hexdigest(),
        "warmups": {"query": {"baseline": value, "current": value}},
        "pairs": {
            "query": [
                {
                    "pair": index,
                    "order": (
                        ["baseline", "current"]
                        if index % 2
                        else ["current", "baseline"]
                    ),
                    "baseline": value,
                    "current": value,
                }
                for index in range(1, 31)
            ]
        },
    }
    verify_bound_report(report, raw, 5.0, "baseline", "current")
    for key, wrong in (
        ("commits", {"baseline": "f" * 40, "current": "b" * 40}),
        ("fixture_sha256", {}),
        ("cache_policy", "other"),
        ("python", "different"),
        ("margin_pct", 10.0),
    ):
        with pytest.raises(ValueError, match="metadata differs"):
            verify_bound_report({**report, key: wrong}, raw, 5.0, "baseline", "current")
    with pytest.raises(ValueError, match="margin"):
        verify_bound_report(report, raw, 10.0, "baseline", "current")
    damaged = deepcopy(report)
    damaged["pairs"]["query"][0]["baseline"] = {
        "payload_sha256": "d" * 64,
        "wall_ns": 100,
    }
    with pytest.raises(ValueError, match="Output digest"):
        verify_bound_report(damaged, raw, 5.0, "baseline", "current")
    missing = deepcopy(report)
    missing["pairs"]["query"].pop()
    with pytest.raises(ValueError, match="differ from registration"):
        verify_bound_report(missing, raw, 5.0, "baseline", "current")
    duplicate = deepcopy(report)
    duplicate["pairs"]["query"].append(duplicate["pairs"]["query"][0])
    with pytest.raises(ValueError, match="duplicate paired repetition"):
        verify_bound_report(duplicate, raw, 5.0, "baseline", "current")
    invalid = deepcopy(report)
    invalid["pairs"]["query"][0]["baseline"]["wall_ns"] = True
    with pytest.raises(ValueError, match="positive integer"):
        verify_bound_report(invalid, raw, 5.0, "baseline", "current")
