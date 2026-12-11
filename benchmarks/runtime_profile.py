import argparse
import json
import os
import signal
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, perf_counter_ns, sleep

from benchmarks.cli_profile import prepare, sample, worker
from benchmarks.performance_gate import paired_statistics

ROOT = Path(__file__).resolve().parents[1]


def rss_snapshot() -> dict[int, tuple[int, int]]:
    text = subprocess.check_output(["ps", "-axo", "pid=,ppid=,rss="], text=True)
    rows = {}
    for line in text.splitlines():
        pid, parent, kib = map(int, line.split())
        rows[pid] = (parent, kib * 1024)
    return rows


def tree_rss(root: int, rows: dict[int, tuple[int, int]]) -> int:
    if root not in rows:
        return 0
    children: dict[int, list[int]] = defaultdict(list)
    for pid, (parent, _) in rows.items():
        children[parent].append(pid)
    visited = set()
    pending = [root]
    total = 0
    while pending:
        pid = pending.pop()
        if pid in visited:
            continue
        visited.add(pid)
        total += rows[pid][1]
        pending.extend(children[pid])
    return total


def profile_tree(command: list[str], interval: float, timeout: float) -> dict:
    samples = []
    start = monotonic()
    with subprocess.Popen(command, start_new_session=True) as process:
        try:
            while process.poll() is None:
                now = monotonic()
                if now - start > timeout:
                    raise TimeoutError("Process tree benchmark timed out")
                rss = tree_rss(process.pid, rss_snapshot())
                if rss:
                    samples.append({"seconds": now - start, "rss_bytes": rss})
                sleep(interval)
        except BaseException:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise
    if not samples:
        raise RuntimeError("No process tree RSS sample")
    return {
        "returncode": process.returncode,
        "interval_seconds": interval,
        "sampled_peak_tree_rss_bytes": max(row["rss_bytes"] for row in samples),
        "samples": samples,
    }


def warm_comparison(repetitions: int, batches: int, batch_size: int) -> None:
    source = ROOT / "src"
    with TemporaryDirectory() as temp:
        root = Path(temp) / "fixture"
        original = prepare(root)
        for case in ("query", "batch", "draft"):
            cold = sample("api_" + case, root, source)
            expected = cold["payload_sha256"]
            assert worker(case, root)["payload_sha256"] == expected
            cold_times: list[float] = []
            warm_times: list[float] = []
            for index in range(repetitions):
                order = ("cold", "warm") if index % 2 == 0 else ("warm", "cold")
                for mode in order:
                    if mode == "cold":
                        result = sample("api_" + case, root, source)
                        cold_times.append(float(result["wall_ns"]))
                    else:
                        start = perf_counter_ns()
                        result = worker(case, root)
                        warm_times.append(float(perf_counter_ns() - start))
                    assert result["payload_sha256"] == expected
            rss = [rss_snapshot()[os.getpid()][1]]
            for _ in range(batches):
                for _ in range(batch_size):
                    assert worker(case, root)["payload_sha256"] == expected
                rss.append(rss_snapshot()[os.getpid()][1])
            report = paired_statistics(cold_times, warm_times)
            report.update(
                workload=case,
                cold_ns=cold_times,
                warm_ns=warm_times,
                payload_sha256=expected,
                warm_rss_bytes=rss,
                calls_per_rss_sample=batch_size,
            )
            print(json.dumps(report), flush=True)
        from epubkit.book.archive import path_digest

        for path, digest in original.items():
            assert path_digest(Path(path)) == digest


def main() -> None:
    parser = argparse.ArgumentParser()
    modes = parser.add_subparsers(dest="mode", required=True)
    warm = modes.add_parser("warm")
    warm.add_argument("--repetitions", type=int, default=30)
    warm.add_argument("--batches", type=int, default=10)
    warm.add_argument("--batch-size", type=int, default=100)
    tree = modes.add_parser("tree")
    tree.add_argument("--interval", type=float, default=0.05)
    tree.add_argument("--timeout", type=float, default=600)
    tree.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.mode == "warm":
        if min(args.repetitions, args.batches, args.batch_size) < 1:
            parser.error("Warm sample counts must be positive")
        warm_comparison(args.repetitions, args.batches, args.batch_size)
    else:
        command = args.command
        if command[:1] == ["--"]:
            command = command[1:]
        if not command or min(args.interval, args.timeout) <= 0:
            parser.error("Provide a command and positive interval and timeout")
        result = profile_tree(command, args.interval, args.timeout)
        print(json.dumps(result), file=sys.stderr, flush=True)
        raise SystemExit(result["returncode"])


if __name__ == "__main__":
    main()
