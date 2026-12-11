import argparse
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from statistics import median

MIN_PAIRS = 30
BOOTSTRAP = 10_000


def p95(values: list[float]) -> float:
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def paired_statistics(
    baseline: list[float], candidate: list[float], margin: float = 5.0
) -> dict:
    if len(baseline) != len(candidate) or not baseline:
        raise ValueError("Expected nonempty matched samples")
    if not all(math.isfinite(value) and value > 0 for value in baseline + candidate):
        raise ValueError("Timings must be finite and positive")
    changes = [
        100 * (after / before - 1)
        for before, after in zip(baseline, candidate, strict=True)
    ]
    rng = random.Random(20261211)
    estimates = sorted(
        median(rng.choices(changes, k=len(changes))) for _ in range(BOOTSTRAP)
    )
    lower = estimates[math.floor((BOOTSTRAP - 1) * 0.025)]
    upper = estimates[math.ceil((BOOTSTRAP - 1) * 0.975)]
    if len(changes) < MIN_PAIRS:
        status = "exploratory"
    elif lower > margin:
        status = "regression"
    elif upper <= margin:
        status = "within_margin"
    else:
        status = "inconclusive"
    return {
        "n": len(changes),
        "margin_pct": margin,
        "baseline_median": median(baseline),
        "candidate_median": median(candidate),
        "baseline_p95": p95(baseline),
        "candidate_p95": p95(candidate),
        "paired_median_change_pct": median(changes),
        "paired_bootstrap_95_pct": [lower, upper],
        "timing_status": status,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--margin", type=float, default=5.0)
    parser.add_argument("--gate", action="store_true")
    args = parser.parse_args()
    groups: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    seen = set()
    raw = args.report.read_text(encoding="utf-8")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError:
        document = None
    if isinstance(document, dict) and "pairs" in document:
        rows = [
            {
                "workload": workload,
                "sample": pair["pair"],
                "metrics": pair,
            }
            for workload, pairs in document["pairs"].items()
            for pair in pairs
        ]
    else:
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    for row in rows:
        key = (row["workload"], row["sample"])
        if key in seen:
            raise ValueError(f"Duplicate registered sample: {key}")
        seen.add(key)
        values = row["metrics"]
        groups[row["workload"]].append(
            (values[args.baseline], values[args.candidate])
        )
    if not groups:
        raise ValueError("No paired workloads")
    failed = False
    for workload, pairs in sorted(groups.items()):
        key = "wall_ns" if "wall_ns" in pairs[0][0] else "total_seconds"
        result = paired_statistics(
            [float(a[key]) for a, _ in pairs],
            [float(b[key]) for _, b in pairs],
            args.margin,
        )
        if all("payload_sha256" in a and "payload_sha256" in b for a, b in pairs):
            output = (
                "equal"
                if all(a["payload_sha256"] == b["payload_sha256"] for a, b in pairs)
                else "changed"
            )
        else:
            output = "unverified"
        result.update(workload=workload, unit=key, output=output)
        if output != "equal" or result["timing_status"] != "within_margin":
            failed = True
        print(json.dumps(result), flush=True)
    if args.gate and failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
