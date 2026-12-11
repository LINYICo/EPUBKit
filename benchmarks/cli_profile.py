import argparse
import json
import math
import os
import platform
import resource
import subprocess
import sys
from collections.abc import Callable
from hashlib import file_digest, sha256
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from statistics import median
from time import perf_counter_ns, process_time_ns
from typing import Any

REPETITIONS = 30
CACHE_POLICY = "isolated per checkout; writable warmup; read-only measured runs"
CASES = (
    "help",
    "query",
    "compact",
    "batch",
    "draft",
    "exact",
    "full",
    "api_query",
    "api_batch",
    "api_inventory",
    "api_draft",
    "api_exact",
    "api_full",
)
RESOURCE = "EPUB/text/chapter-0.xhtml"


def prepare(
    root: Path, *, chapter_count: int = 50, paragraphs: int = 1000
) -> dict[str, str]:
    from epubkit.book.archive import path_digest
    from epubkit.draft import (
        DraftChapterPut,
        DraftCreate,
        DraftEdit,
        DraftMetadata,
        create_draft,
        edit_draft,
    )
    from epubkit.models import CreateChapter, CreateRequest
    from epubkit.publication.build import build_publication

    root.mkdir(parents=True, exist_ok=False)
    text = root / "chapter.txt"
    text.write_text(
        "Synthetic chapter 猫 repeated text.\n" * paragraphs, encoding="utf-8"
    )
    book = root / "book.epub"
    draft = root / "book.epubkit"
    chapters = [
        CreateChapter(
            title=f"Chapter {index}",
            filename=f"chapter-{index}.xhtml",
            source=str(text),
            sha256=path_digest(text),
            format="txt",
        )
        for index in range(chapter_count)
    ]
    build_publication(
        CreateRequest(
            operation="publication.create",
            output=str(book),
            title="Benchmark",
            language="en",
            chapters=chapters,
        ),
        book,
    )
    create_draft(
        DraftCreate(
            operation="draft.create",
            output=str(draft),
            metadata=DraftMetadata(title="Benchmark", language="en"),
        )
    )
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(draft),
            expected_revision=0,
            operations=[
                DraftChapterPut(
                    operation="draft.chapter_put", id=f"chapter-{index}", chapter=item
                )
                for index, item in enumerate(chapters)
            ],
        )
    )
    query = {"kind": "content", "resource": RESOURCE, "text": "猫", "limit": 20}
    requests = {
        "query": {"source": str(book), **query},
        "batch": {
            "operation": "query.batch",
            "source": str(book),
            "source_sha256": path_digest(book),
            "queries": [{**query, "offset": offset} for offset in range(0, 100, 20)],
        },
        "draft": {
            "operation": "draft.query",
            "source": str(draft),
            "kind": "native",
            "native": {"source": str(draft), **query},
        },
    }
    page_size = min(100, max(1, (chapter_count + 10) // 10))
    requests["inventory"] = {
        "operation": "query.batch",
        "source": str(book),
        "source_sha256": path_digest(book),
        "queries": [
            {"kind": kind, "offset": offset, "limit": page_size}
            for kind in ("spine", "resources")
            for offset in range(0, page_size * 10, page_size)
        ],
    }
    for name, request in requests.items():
        (root / f"{name}.json").write_text(json.dumps(request), encoding="utf-8")
    return fixture_hashes(root)


def timed[T](
    stages: dict[str, dict[str, int]], name: str, function: Callable[[], T]
) -> T:
    wall, cpu = perf_counter_ns(), process_time_ns()
    value = function()
    stages[name] = {
        "wall_ns": perf_counter_ns() - wall,
        "cpu_ns": process_time_ns() - cpu,
    }
    return value


def payload_digest(case: str, data: bytes) -> str:
    if case == "help":
        return sha256(data).hexdigest()
    value = json.loads(data)
    if case == "draft":
        value.setdefault("issues", [])
        value.setdefault("next_offset", None)
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def query_phases[T](
    stages: dict[str, dict[str, int]],
    root: Path,
    case: str,
    parse: Callable[[bytes], T],
    execute: Callable[[T], object],
) -> object:
    payload = timed(
        stages, "request_read", lambda: (root / f"{case}.json").read_bytes()
    )
    request = timed(stages, "request_parse", lambda: parse(payload))
    return timed(stages, "query_execution", lambda: execute(request))


def peak_memory() -> dict[str, int | str]:
    raw = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    fallback = raw // 1024 if sys.platform == "darwin" else raw
    if sys.platform == "linux":
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return {
                    "peak_rss_kib": int(line.split()[1]),
                    "rusage_peak_rss_kib": fallback,
                    "rss_method": "proc_self_VmHWM",
                }
        raise RuntimeError("Linux process high-water mark unavailable")
    return {"peak_rss_kib": fallback, "rss_method": "getrusage"}


def worker(case: str, root: Path) -> dict[str, Any]:
    stages: dict[str, dict[str, int]] = {}
    models = timed(stages, "models_import", lambda: import_module("epubkit.models"))
    if case == "draft":
        draft = timed(stages, "dispatch_import", lambda: import_module("epubkit.draft"))
        value = query_phases(
            stages,
            root,
            case,
            draft.DraftQuery.model_validate_json,
            draft.query_draft,
        )
    else:
        engine = timed(
            stages, "dispatch_import", lambda: import_module("epubkit.engine")
        )
        if case == "query":
            value = query_phases(
                stages,
                root,
                case,
                models.QueryRequest.model_validate_json,
                engine.query_book,
            )
        elif case in {"batch", "inventory"}:
            from epubkit.models.query import BatchQuery

            value = query_phases(
                stages,
                root,
                case,
                BatchQuery.model_validate_json,
                lambda request: engine.query_batch(request, compact=True),
            )
        elif case in {"exact", "full"}:
            value = timed(
                stages,
                "schema_generation",
                lambda: engine.tool_specs(
                    True, operation="metadata.node_replace" if case == "exact" else None
                ),
            )
        else:
            raise ValueError(f"Unknown API profile: {case}")
    data = timed(
        stages,
        "serialization",
        lambda: (
            value.model_dump_json()
            if isinstance(value, models.Contract)
            else json.dumps(value, ensure_ascii=False)
        ).encode(),
    )
    return {
        "source_module": models.__file__,
        "stages": stages,
        "payload_bytes": len(data),
        "raw_payload_sha256": sha256(data).hexdigest(),
        "payload_sha256": payload_digest(case, data),
        **peak_memory(),
    }


def command(case: str, root: Path) -> list[str]:
    if case.startswith("api_"):
        return [
            sys.executable,
            str(Path(__file__).resolve()),
            "worker",
            case.removeprefix("api_"),
            str(root),
        ]
    base = [sys.executable, "-m", "epubkit"]
    if case == "help":
        return [*base, "--help"]
    if case in {"exact", "full"}:
        args = ["--operation", "metadata.node_replace"] if case == "exact" else []
        return [*base, "tools", "--schema", *args]
    request = "query" if case == "compact" else case
    flags = ["--compact"] if case in {"compact", "batch"} else []
    return [*base, "query", str(root / f"{request}.json"), *flags]


def child_cpu_ns() -> int:
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return round((usage.ru_utime + usage.ru_stime) * 1_000_000_000)


def sample(
    case: str,
    root: Path,
    source: Path,
    *,
    cache_prefix: Path | None = None,
    warmup: bool = False,
) -> dict[str, Any]:
    environment = {
        **os.environ,
        "PYTHONPATH": str(source),
        "PYTHONHASHSEED": "0",
        "PYTHONNOUSERSITE": "1",
        "NO_COLOR": "1",
    }
    if cache_prefix is not None:
        environment["PYTHONPYCACHEPREFIX"] = str(cache_prefix)
        if warmup:
            environment.pop("PYTHONDONTWRITEBYTECODE", None)
        else:
            environment["PYTHONDONTWRITEBYTECODE"] = "1"
    wall, cpu = perf_counter_ns(), child_cpu_ns()
    process = subprocess.run(
        command(case, root),
        env=environment,
        capture_output=True,
        check=True,
        timeout=60,
    )
    result = {
        "wall_ns": perf_counter_ns() - wall,
        "cpu_ns": child_cpu_ns() - cpu,
    }
    if case.startswith("api_"):
        measured = json.loads(process.stdout)
        if not Path(measured.pop("source_module")).resolve().is_relative_to(source):
            raise RuntimeError("Benchmark imported the wrong checkout")
        return {**result, **measured}
    return {
        **result,
        "payload_bytes": len(process.stdout),
        "raw_payload_sha256": sha256(process.stdout).hexdigest(),
        "payload_sha256": payload_digest(
            "query" if case == "compact" else case, process.stdout
        ),
    }


def metrics(values: list[int | float]) -> dict[str, int | float]:
    return {
        "median": median(values),
        "min": min(values),
        "max": max(values),
        "p95": sorted(values)[math.ceil(len(values) * 0.95) - 1],
    }


def paired_summary(
    pairs: list[dict[str, Any]], key: str, stage: str | None = None
) -> dict[str, object]:
    def values(label: str) -> list[int | float]:
        return [
            pair[label]["stages"][stage][key] if stage else pair[label][key]
            for pair in pairs
        ]

    baseline, current = values("baseline"), values("current")
    deltas = [
        100 * (new / old - 1)
        for old, new in zip(baseline, current, strict=True)
        if old > 0
    ]
    return {
        "baseline": metrics(baseline),
        "current": metrics(current),
        "paired_change_pct": metrics(deltas) if deltas else None,
        "paired_changes": len(deltas),
        "current_slower_pairs": sum(delta > 0 for delta in deltas),
    }


def file_sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def fixture_hashes(root: Path) -> dict[str, str]:
    names = (
        "book.epub",
        "book.epubkit",
        "chapter.txt",
        "query.json",
        "batch.json",
        "draft.json",
        "inventory.json",
    )
    return {str(root / name): file_sha256(root / name) for name in names}


def registration_metadata(
    sources: dict[str, Path], root: Path, cases: tuple[str, ...], chapter_count: int
) -> dict[str, Any]:
    if sys.platform != "linux":
        raise RuntimeError("Paired CLI profiling requires Linux CPU affinity")
    if len(set(cases)) != len(cases):
        raise ValueError("Duplicate registered workload")
    for path in sources.values():
        status = subprocess.check_output(
            [
                "git",
                "-C",
                str(path.parent),
                "status",
                "--porcelain",
                "--untracked-files=all",
                "--",
                "src/epubkit",
            ],
            text=True,
        )
        if status:
            raise ValueError("Benchmark source tree differs from its registered commit")
    affinity = sorted(os.sched_getaffinity(0))
    return {
        "format": 2,
        "workloads": dict.fromkeys(cases, REPETITIONS),
        "margin_pct": 5.0,
        "commits": {
            label: subprocess.check_output(
                ["git", "-C", str(path.parent), "rev-parse", "HEAD"], text=True
            ).strip()
            for label, path in sources.items()
        },
        "python": sys.version,
        "platform": platform.platform(),
        "dependencies": {
            name: version(name)
            for name in (
                "pydantic",
                "typer",
                "lxml",
                "tinycss2",
                "cssselect2",
                "fonttools",
                "brotli",
                "pillow",
                "memray",
            )
        },
        "original_affinity": affinity,
        "selected_cpu": affinity[0],
        "fixture_sha256": fixture_hashes(root),
        "repetitions": REPETITIONS,
        "chapter_count": chapter_count,
        "cache_policy": CACHE_POLICY,
    }


def register(
    baseline: Path,
    current: Path,
    root: Path,
    cases: tuple[str, ...],
    chapter_count: int,
    registration: Path,
) -> None:
    root = root.resolve()
    if registration.resolve().is_relative_to(root):
        raise ValueError("Registration must be outside the measured directory")
    if registration.exists():
        raise FileExistsError(registration)
    prepare(root, chapter_count=chapter_count)
    record = registration_metadata(
        {"baseline": baseline.resolve(), "current": current.resolve()},
        root,
        cases,
        chapter_count,
    )
    with registration.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2)


def compare(
    baseline: Path,
    current: Path,
    root: Path,
    cases: tuple[str, ...] = CASES,
    chapter_count: int = 50,
    registration: Path | None = None,
) -> None:
    if sys.platform != "linux":
        raise RuntimeError("Paired CLI profiling requires Linux CPU affinity")
    sources = {"baseline": baseline.resolve(), "current": current.resolve()}
    root = root.resolve()
    registration_digest = None
    if registration is None:
        prepare(root, chapter_count=chapter_count)
    else:
        raw = registration.read_bytes()
        registration_digest = sha256(raw).hexdigest()
        if registration.resolve().is_relative_to(root):
            raise ValueError("Registration must be outside the measured directory")
        if json.loads(raw) != registration_metadata(
            sources, root, cases, chapter_count
        ):
            raise ValueError("Prepared workload differs from registration")
        if (root / "report.json").exists() or (root / "pycache").exists():
            raise ValueError("Registered measurement directory has already been used")
    metadata = registration_metadata(sources, root, cases, chapter_count)
    original = metadata["fixture_sha256"]
    affinity = metadata["original_affinity"]
    os.sched_setaffinity(0, {affinity[0]})
    try:
        all_pairs: dict[str, list[dict[str, Any]]] = {}
        summaries: dict[str, object] = {}
        warmup_records: dict[str, dict[str, Any]] = {}
        caches = {label: root / "pycache" / label for label in sources}
        for case in cases:
            warmups = {
                label: sample(case, root, path, cache_prefix=caches[label], warmup=True)
                for label, path in sources.items()
            }
            warmup_records[case] = warmups
            pairs = []
            for index in range(REPETITIONS):
                order = (
                    ("baseline", "current")
                    if index % 2 == 0
                    else ("current", "baseline")
                )
                pair: dict[str, Any] = {
                    "pair": index + 1,
                    "order": order,
                    "load_average": os.getloadavg(),
                    **{
                        label: sample(
                            case, root, sources[label], cache_prefix=caches[label]
                        )
                        for label in order
                    },
                }
                for label in order:
                    if (
                        pair[label]["payload_sha256"]
                        != warmups[label]["payload_sha256"]
                    ):
                        raise RuntimeError(f"Unstable output: {case} {label}")
                pairs.append(pair)
            if case.removeprefix("api_") not in {"exact", "full"} and (
                warmups["baseline"]["payload_sha256"]
                != warmups["current"]["payload_sha256"]
            ):
                raise RuntimeError(f"Query or help output differs: {case}")
            all_pairs[case] = pairs
            summary = {
                key: paired_summary(pairs, key)
                for key in ("wall_ns", "cpu_ns", "payload_bytes")
            }
            if case.startswith("api_"):
                summary["peak_rss_kib"] = paired_summary(pairs, "peak_rss_kib")
                for stage in warmups["baseline"]["stages"]:
                    for key in ("wall_ns", "cpu_ns"):
                        summary[f"{stage}.{key}"] = paired_summary(pairs, key, stage)
            summaries[case] = summary
            print(f"CLI_PROFILE_SUMMARY {case} {json.dumps(summary)}", flush=True)
        for path, expected in original.items():
            if file_sha256(Path(path)) != expected:
                raise RuntimeError("Benchmark fixture changed")
    finally:
        os.sched_setaffinity(0, set(affinity))
    report = {
        **metadata,
        "registration_sha256": registration_digest,
        "summary": summaries,
        "warmups": warmup_records,
        "pairs": all_pairs,
    }
    (root / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        "CLI_PROFILE_ENV "
        + json.dumps({k: v for k, v in report.items() if k not in {"summary", "pairs"}})
    )
    for case, pairs in all_pairs.items():
        print(f"CLI_PROFILE_RAW {case} {json.dumps(pairs)}")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("register", "compare"):
        command_parser = sub.add_parser(action)
        command_parser.add_argument("baseline", type=Path)
        command_parser.add_argument("current", type=Path)
        command_parser.add_argument("root", type=Path)
        command_parser.add_argument("--case", action="append", choices=CASES)
        command_parser.add_argument("--chapters", type=int, default=50)
        command_parser.add_argument(
            "--registration", type=Path, required=action == "register"
        )
    worker_parser = sub.add_parser("worker")
    worker_parser.add_argument("case")
    worker_parser.add_argument("root", type=Path)
    args = parser.parse_args()
    if args.action in {"register", "compare"}:
        if args.chapters < 1:
            parser.error("Chapter count must be positive")
        action = register if args.action == "register" else compare
        action(
            args.baseline,
            args.current,
            args.root,
            tuple(args.case) if args.case else CASES,
            args.chapters,
            args.registration,
        )
    else:
        print(json.dumps(worker(args.case, args.root)))


if __name__ == "__main__":
    main()
