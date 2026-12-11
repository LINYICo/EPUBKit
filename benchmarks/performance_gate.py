import argparse
import json
import math
import random
import re
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import median

MIN_PAIRS = 30
BOOTSTRAP = 10_000


def p95(values: list[float]) -> float:
    return sorted(values)[math.ceil(len(values) * 0.95) - 1]


def paired_statistics(
    baseline: list[float], candidate: list[float], margin: float = 5.0
) -> dict:
    if not math.isfinite(margin) or margin < 0:
        raise ValueError("Regression margin must be finite and nonnegative")
    if len(baseline) != len(candidate) or not baseline:
        raise ValueError("Expected nonempty matched samples")
    if not all(math.isfinite(value) and value > 0 for value in baseline + candidate):
        raise ValueError("Timings must be finite and positive")
    changes = [
        100 * (after / before - 1)
        for before, after in zip(baseline, candidate, strict=True)
    ]
    if len(set(changes)) == 1:
        lower = upper = changes[0]
    else:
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


def output_status(pairs: list[tuple[dict, dict]]) -> str:
    hashes = [
        [side.get("payload_sha256") for side in arm] for arm in zip(*pairs, strict=True)
    ]
    if not all(
        isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value)
        for arm in hashes
        for value in arm
    ):
        return "unverified"
    if any(len(set(arm)) != 1 for arm in hashes):
        return "unstable"
    return "equal" if hashes[0] == hashes[1] else "changed"


def verify_registration(seen: set[tuple[str, int]], registration: dict) -> None:
    workloads = registration["workloads"]
    if not isinstance(workloads, dict) or not workloads:
        raise ValueError("Missing registered workload matrix")
    if any(type(n) is not int or n < MIN_PAIRS for n in workloads.values()):
        raise ValueError("Registered workloads require at least 30 pairs")
    expected = {
        (workload, index)
        for workload, repetitions in workloads.items()
        for index in range(1, repetitions + 1)
    }
    if seen != expected:
        raise ValueError("Observed workloads or repetitions differ from registration")


def verify_bound_report(
    document: dict,
    registration_bytes: bytes,
    margin: float,
    baseline: str,
    candidate: str,
) -> None:
    registration = json.loads(registration_bytes)
    if registration.get("format") != 2 or document.get("format") != 2:
        raise ValueError("Formal gate requires version 2 premeasurement registration")
    if document.get("registration_sha256") != sha256(registration_bytes).hexdigest():
        raise ValueError("Registration digest differs")
    fields = (
        "workloads",
        "commits",
        "python",
        "platform",
        "dependencies",
        "original_affinity",
        "selected_cpu",
        "fixture_sha256",
        "repetitions",
        "chapter_count",
        "cache_policy",
        "margin_pct",
    )
    if any(
        key not in registration or document.get(key) != registration[key]
        for key in fields
    ):
        raise ValueError("Report metadata differs from registration")
    if margin != registration["margin_pct"] or margin != 5.0:
        raise ValueError(
            "Formal regression margin must match the registered 5% threshold"
        )
    commits = registration["commits"]
    if (
        set(commits) != {baseline, candidate}
        or len(set(commits.values())) != 2
        or not all(
            re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value)
            for value in commits.values()
        )
    ):
        raise ValueError("Invalid registered commits")
    fixtures = registration["fixture_sha256"]
    if not fixtures or not all(
        re.fullmatch(r"[0-9a-f]{64}", value) for value in fixtures.values()
    ):
        raise ValueError("Invalid registered fixture digests")
    pairs_by_workload = document["pairs"]
    seen: set[tuple[str, int]] = set()
    for workload, pairs in pairs_by_workload.items():
        for pair in pairs:
            index = pair["pair"]
            key = (workload, index)
            if type(index) is not int or key in seen:
                raise ValueError("Invalid or duplicate paired repetition")
            seen.add(key)
    verify_registration(seen, registration)
    if set(document["warmups"]) != set(registration["workloads"]):
        raise ValueError("Missing registered warmups")
    for workload, pairs in pairs_by_workload.items():
        warmups = document["warmups"][workload]
        for pair in pairs:
            order = [baseline, candidate] if pair["pair"] % 2 else [candidate, baseline]
            if pair["order"] != order:
                raise ValueError("Pair order differs from alternating registration")
            for label in order:
                wall = pair[label].get("wall_ns")
                if type(wall) is not int or wall <= 0:
                    raise ValueError("Formal timing must be a positive integer in ns")
                for key in ("payload_sha256", "raw_payload_sha256"):
                    value = pair[label].get(key)
                    if (
                        not isinstance(value, str)
                        or not re.fullmatch(r"[0-9a-f]{64}", value)
                        or value != warmups[label].get(key)
                    ):
                        raise ValueError("Output digest missing or differs from warmup")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--margin", type=float, default=5.0)
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--registration", type=Path)
    args = parser.parse_args()
    if args.gate and args.registration is None:
        parser.error("--gate requires an independent --registration JSON file")
    if args.baseline == args.candidate:
        parser.error("Baseline and candidate must differ")
    groups: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
    seen = set()
    raw = args.report.read_text(encoding="utf-8")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError:
        document = None
    if isinstance(document, dict) and "pairs" in document:
        expected = set(document["summary"])
        if set(document["pairs"]) != expected or not expected:
            raise ValueError("Incomplete workload matrix")
        for pairs in document["pairs"].values():
            if {pair["pair"] for pair in pairs} != set(
                range(1, document["repetitions"] + 1)
            ):
                raise ValueError("Incomplete paired repetition sequence")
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
        groups[row["workload"]].append((values[args.baseline], values[args.candidate]))
    if not groups:
        raise ValueError("No paired workloads")
    if args.registration is not None:
        registered = args.registration.read_bytes()
        verify_registration(seen, json.loads(registered))
        if args.gate:
            if not isinstance(document, dict) or "pairs" not in document:
                raise ValueError("Formal gate requires a structured paired report")
            verify_bound_report(
                document, registered, args.margin, args.baseline, args.candidate
            )
    failed = False
    for workload, pairs in sorted(groups.items()):
        key = "wall_ns" if "wall_ns" in pairs[0][0] else "total_seconds"
        result = paired_statistics(
            [float(a[key]) for a, _ in pairs],
            [float(b[key]) for _, b in pairs],
            args.margin,
        )
        output = output_status(pairs)
        result.update(workload=workload, unit=key, output=output)
        if output != "equal" or result["timing_status"] != "within_margin":
            failed = True
        print(json.dumps(result), flush=True)
    if args.gate and failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
