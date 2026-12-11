import argparse
import json
import sys
from pathlib import Path, PurePosixPath
from resource import RUSAGE_SELF, getrusage
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import BadZipFile, ZipFile

from epubkit.book.archive import check_archive, member_digest, path_digest
from epubkit.book.package import Package
from epubkit.engine import inspect_book, query_batch, query_book, tool_specs
from epubkit.models import (
    EditRequest,
    EditResult,
    EPUBError,
    MediaContext,
    MetadataReplace,
    QueryRequest,
    ResourceRename,
)
from epubkit.models.query import BatchQuery, QueryOptions
from epubkit.transaction import execute
from epubkit.validation import validate

REFERENCE_EDITS = {
    "bible": ("OEBPS/pgepub.css", False),
    "japanese-vertical": ("OPS/css/vertical.css", True),
    "mathml": ("EPUB/css/commonltr.css", True),
}


def failure(exc: Exception) -> dict[str, object]:
    result: dict[str, object] = {
        "ok": False,
        "code": exc.code if isinstance(exc, EPUBError) else type(exc).__name__,
        "message": str(exc)[:500],
    }
    if isinstance(exc, EPUBError) and exc.details:
        payload = exc.details.get("report")
        messages = payload.get("messages", []) if isinstance(payload, dict) else []
        errors = [
            message
            for message in messages
            if isinstance(message, dict)
            and str(message.get("severity", "")).lower() in {"error", "fatal"}
        ]
        if errors:
            result["error_count"] = len(errors)
            result["error_examples"] = errors[:10]
    return result


def json_bytes(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


def agent_queries(book: Path, digest: str) -> dict[str, object]:
    queries = [
        QueryOptions(kind="spine", include_digest=True),
        QueryOptions(kind="resources"),
        QueryOptions(kind="references", limit=20),
        QueryOptions(kind="references", offset=20, limit=20),
        QueryOptions(kind="references", count_only=True),
    ]
    start = perf_counter()
    separate = [
        query_book(
            QueryRequest(source=str(book), repairable=True, **options.model_dump())
        ).model_dump()
        for options in queries
    ]
    separate_seconds = perf_counter() - start
    request = BatchQuery(
        operation="query.batch",
        source=str(book),
        source_sha256=digest,
        repairable=True,
        queries=queries,
    )
    start = perf_counter()
    compact = query_batch(request, compact=True)
    batch_seconds = perf_counter() - start
    rows = compact["results"]
    if not isinstance(rows, list) or len(rows) != len(separate):
        raise RuntimeError("Unexpected compact batch results")
    for full, row in zip(separate, rows, strict=True):
        if any(full[key] != value for key, value in row.items()):
            raise RuntimeError("Compact batch results differ from separate queries")
    return {
        "ok": True,
        "separate_calls": len(queries),
        "batch_calls": 1,
        "separate_json_bytes": sum(json_bytes(row) for row in separate),
        "compact_batch_json_bytes": json_bytes(compact),
        "category_schema_bytes": json_bytes(tool_specs(True, "content")),
        "operation_schema_bytes": json_bytes(
            tool_specs(True, operation="content.replace_text")
        ),
        "separate_seconds": separate_seconds,
        "batch_seconds": batch_seconds,
    }


def edit_outcome(result: EditResult, seconds: float) -> dict[str, object]:
    baseline = bool((result.validation or {}).get("baseline_errors_preserved"))
    return {
        "ok": result.published,
        "validated": result.validated,
        "baseline_exception": baseline,
        "status": (
            "strict"
            if result.published and result.validated
            else "baseline_exception"
            if result.published and baseline
            else "failed"
        ),
        "seconds": seconds,
    }


def reference_edit(
    book: Path, digest: str, resource: str, reject: bool, allow_existing_errors: bool
) -> dict[str, object]:
    reference = QueryRequest(
        source=str(book), kind="references", resource=resource, limit=100
    )
    before = query_book(reference)
    if not before.total:
        raise RuntimeError("Reference fixture has no references to the stylesheet")
    resource_path = PurePosixPath(resource)
    destination = str(resource_path.with_stem(resource_path.stem + "-benchmark"))
    with ZipFile(book) as original:
        expected_sha256 = member_digest(original, resource)
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "renamed.epub"
            start = perf_counter()
            try:
                result = execute(
                    EditRequest(
                        source=str(book),
                        output=str(output),
                        source_sha256=digest,
                        allow_existing_errors=allow_existing_errors,
                        operations=[
                            ResourceRename(
                                operation="resource.rename",
                                resource=resource,
                                destination=destination,
                                expected_sha256=expected_sha256,
                                expected_references=before.total,
                            ),
                        ],
                    )
                )
            except EPUBError as exc:
                if (
                    reject
                    and exc.code == "INCOMPLETE_REFERENCES"
                    and not output.exists()
                ):
                    issues = (exc.details or {}).get("issues")
                    return {
                        "status": "safe_reject",
                        "code": exc.code,
                        "issues": issues,
                        "resource": resource,
                    }
                raise
            outcome = edit_outcome(result, perf_counter() - start)
            if reject or not result.published or before.next_offset is not None:
                raise RuntimeError("Unexpected resource relocation outcome")
            after = query_book(
                reference.model_copy(
                    update={"source": str(output), "resource": destination}
                )
            )
            old_target = query_book(
                reference.model_copy(update={"source": str(output)})
            )
            if (
                not after.coverage_complete
                or after.total != before.total
                or old_target.total != 0
                or [
                    (row.source, row.attribute, row.fragment)
                    for row in after.references
                ]
                != [
                    (row.source, row.attribute, row.fragment)
                    for row in before.references
                ]
            ):
                raise RuntimeError("Stylesheet references changed during relocation")
            with ZipFile(output) as edited:
                unaffected = set(original.namelist()) - {
                    resource,
                    *(row.source for row in before.references),
                }
                if (
                    set(edited.namelist())
                    != (set(original.namelist()) - {resource}) | {destination}
                    or member_digest(edited, destination) != expected_sha256
                    or any(
                        original.read(name) != edited.read(name) for name in unaffected
                    )
                ):
                    raise RuntimeError("Stylesheet relocation changed unrelated bytes")
            return {
                **outcome,
                "resource": resource,
                "destination": destination,
                "reference_count": after.total,
            }


def profile(book: Path, sample_id: str | None = None) -> dict[str, object]:
    digest = path_digest(book)
    report: dict[str, object] = {
        "sample": book.name,
        "sha256": digest,
        "archive_bytes": book.stat().st_size,
        "python": sys.version,
        "platform": sys.platform,
    }
    with ZipFile(book) as archive:
        report["container_issue"] = check_archive(archive, repairable=True)
        infos = archive.infolist()
        report["members"] = len(infos)
        report["expanded_bytes"] = sum(info.file_size for info in infos)
    inspection = inspect_book(book, repairable=True)
    report["version"] = inspection.version
    report["protected"] = inspection.protected
    report["titles"] = inspection.metadata.get("title", [])
    metrics: dict[str, object] = {}
    report["metrics"] = metrics
    try:
        metrics["agent_queries"] = agent_queries(book, digest)
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        metrics["agent_queries"] = failure(exc)
    for kind in ("inspect", "content", "navigation", "references", "style_inventory"):
        times = []
        issues: list[str] = []
        try:
            for _ in range(7):
                start = perf_counter()
                if kind == "inspect":
                    inspect_book(book, repairable=True)
                else:
                    result = query_book(
                        QueryRequest(
                            source=str(book),
                            kind=kind,
                            repairable=True,
                            text="the" if kind == "content" else None,
                        )
                    )
                    issues = result.issues
                times.append(perf_counter() - start)
            metrics[kind] = {
                "ok": True,
                "median_seconds": median(times),
                "p95_seconds": quantiles(times, n=20, method="inclusive")[-1],
                "coverage_issues": len(issues),
                "issue_examples": issues[:5],
            }
        except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
            metrics[kind] = failure(exc)
    try:
        documents = query_book(
            QueryRequest(source=str(book), repairable=True, limit=1)
        ).documents
        if documents:
            resource = documents[0].resource
            start = perf_counter()
            analysis = query_book(
                QueryRequest(
                    source=str(book),
                    repairable=True,
                    kind="style_cascade",
                    resource=resource,
                    path=[2],
                    style_property="font-family",
                )
            )
            metrics["style_cascade"] = {
                "ok": True,
                "seconds": perf_counter() - start,
                "resource": resource,
                "status": analysis.cascade.status if analysis.cascade else None,
                "coverage_issues": len(analysis.issues),
                "issue_examples": analysis.issues[:5],
            }
            context = MediaContext(media_type="screen")
            scenario = query_book(
                QueryRequest(
                    source=str(book),
                    repairable=True,
                    kind="style_cascade",
                    resource=resource,
                    path=[2],
                    style_property="font-family",
                    media_context=context,
                )
            )
            metrics["style_cascade_screen"] = {
                "ok": True,
                "context": context.model_dump(),
                "status": scenario.cascade.status if scenario.cascade else None,
                "coverage_issues": len(scenario.issues),
                "issue_examples": scenario.issues[:5],
            }
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        metrics["style_cascade"] = failure(exc)
    try:
        with ZipFile(book) as archive:
            stylesheets = sorted(
                item.resource
                for item in Package(archive).resources()
                if item.media_type == "text/css" and item.resource is not None
            )
        if stylesheets:
            start = perf_counter()
            dependencies = query_book(
                QueryRequest(
                    source=str(book),
                    repairable=True,
                    kind="style_dependencies",
                    resource=stylesheets[0],
                    limit=20,
                )
            )
            status_counts: dict[str, int] = {}
            for row in dependencies.style_dependencies:
                status_counts[row.status] = status_counts.get(row.status, 0) + 1
            metrics["style_dependencies"] = {
                "ok": True,
                "seconds": perf_counter() - start,
                "resource": stylesheets[0],
                "rules_sampled": len(dependencies.style_dependencies),
                "statuses": status_counts,
                "next_offset": dependencies.next_offset,
                "coverage_issues": len(dependencies.issues),
                "issue_examples": dependencies.issues[:5],
            }
        else:
            metrics["style_dependencies"] = {"skipped": "No declared external CSS"}
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        metrics["style_dependencies"] = failure(exc)
    try:
        documents = query_book(
            QueryRequest(source=str(book), repairable=True, limit=1)
        ).documents
        if documents:
            start = perf_counter()
            usage = query_book(
                QueryRequest(
                    source=str(book),
                    repairable=True,
                    kind="font_usage",
                    resource=documents[0].resource,
                    path=[2],
                    characters="ABC猫é",
                    media_context=MediaContext(media_type="screen"),
                )
            )
            metrics["font_usage"] = {
                "ok": True,
                "seconds": perf_counter() - start,
                "resource": documents[0].resource,
                "status": usage.font_usage.status if usage.font_usage else None,
                "families": usage.font_usage.families if usage.font_usage else [],
                "face_count": (
                    usage.font_usage.matching_faces if usage.font_usage else 0
                ),
                "local_coverage": (
                    usage.font_usage.model_dump() if usage.font_usage else None
                ),
                "fonts": [
                    {
                        "resource": font.resource,
                        "covered_characters": font.covered_characters,
                        "missing_characters": font.missing_characters,
                    }
                    for font in usage.fonts
                ],
                "face_coverage": [
                    {
                        "family": face.family,
                        "eligible_characters": face.eligible_characters,
                        "excluded_characters": face.excluded_characters,
                        "coverage": [item.model_dump() for item in face.coverage],
                    }
                    for face in usage.font_faces
                ],
                "coverage_issues": len(usage.issues),
                "issue_examples": usage.issues[:5],
            }
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        metrics["font_usage"] = failure(exc)
    try:
        start = perf_counter()
        font_refs = query_book(
            QueryRequest(
                source=str(book), repairable=True, kind="font_references", limit=20
            )
        )
        metrics["font_references"] = {
            "ok": True,
            "seconds": perf_counter() - start,
            "fonts": [
                {
                    "resource": row.resource,
                    "status": row.status,
                    "reference_count": row.reference_count,
                    "removable_candidate": row.removable_candidate,
                }
                for row in font_refs.font_references
            ],
            "next_offset": font_refs.next_offset,
            "coverage_issues": len(font_refs.issues),
            "issue_examples": font_refs.issues[:5],
        }
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        metrics["font_references"] = failure(exc)
    if not inspection.protected and (
        inspection.version == "2.0" or inspection.container_issue is not None
    ):
        try:
            with TemporaryDirectory() as temporary:
                start = perf_counter()
                migrated = execute(
                    EditRequest(
                        source=str(book),
                        output=str(Path(temporary) / "migrated.epub"),
                        source_sha256=digest,
                        operations=[],
                    )
                )
                report["migration"] = {
                    "ok": migrated.published,
                    "validated": migrated.validated,
                    "version": migrated.version,
                    "seconds": perf_counter() - start,
                }
        except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
            report["migration"] = failure(exc)
    try:
        start = perf_counter()
        accepted, diagnostic_report = validate(book)
        payload = diagnostic_report.get("report")
        messages = payload.get("messages", []) if isinstance(payload, dict) else []
        errors = [
            message
            for message in messages
            if isinstance(message, dict)
            and str(message.get("severity", "")).lower() in {"error", "fatal"}
        ]
        report["baseline_validation"] = {
            "accepted": accepted,
            "seconds": perf_counter() - start,
            "error_count": len(errors),
            "error_examples": errors[:10],
        }
        titles = inspection.metadata.get("title", [])
        if not inspection.protected and len(titles) == 1:
            with TemporaryDirectory() as temporary:
                start = perf_counter()
                edited = execute(
                    EditRequest(
                        source=str(book),
                        output=str(Path(temporary) / "edited.epub"),
                        source_sha256=digest,
                        operations=[
                            MetadataReplace(
                                field="title",
                                expected=titles[0],
                                value=titles[0] + " (benchmark)",
                            )
                        ],
                        allow_existing_errors=not accepted
                        and inspection.version == "3.0",
                    )
                )
                report["edit"] = edit_outcome(edited, perf_counter() - start)
        else:
            report["edit"] = {
                "status": "skipped",
                "skipped": (
                    "Protected publication"
                    if inspection.protected
                    else "No title"
                    if not titles
                    else "Multiple titles"
                ),
                "title_count": len(titles),
            }
        if sample_id in REFERENCE_EDITS:
            resource, reject = REFERENCE_EDITS[sample_id]
            try:
                report["reference_edit"] = reference_edit(
                    book,
                    digest,
                    resource,
                    reject,
                    not accepted and inspection.version == "3.0",
                )
            except (
                EPUBError,
                OSError,
                ValueError,
                KeyError,
                BadZipFile,
                RuntimeError,
            ) as exc:
                report["reference_edit"] = {"status": "failed", **failure(exc)}
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        report["edit"] = {"status": "failed", **failure(exc)}
    report["source_unchanged"] = path_digest(book) == digest
    if not report["source_unchanged"]:
        raise RuntimeError("Benchmark source changed")
    rss = getrusage(RUSAGE_SELF).ru_maxrss
    report["process_peak_rss_bytes"] = rss if sys.platform == "darwin" else rss * 1024
    return report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("book", type=Path)
    parser.add_argument("--sample-id")
    args = parser.parse_args()
    book = args.book
    try:
        result = profile(book, args.sample_id)
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        print(
            json.dumps(
                {"sample": book.name, "profile": failure(exc)}, ensure_ascii=False
            )
        )
        raise SystemExit(1) from exc
    print(json.dumps(result, ensure_ascii=False))
    for section in ("edit", "reference_edit"):
        outcome = result.get(section)
        if isinstance(outcome, dict) and outcome.get("status") == "failed":
            raise SystemExit(1)


if __name__ == "__main__":
    main()
