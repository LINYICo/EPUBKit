import json
import sys
from pathlib import Path
from resource import RUSAGE_SELF, getrusage
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import BadZipFile, ZipFile

from epubkit.book.archive import check_archive, path_digest
from epubkit.book.package import Package
from epubkit.engine import inspect_book, query_book
from epubkit.models import (
    EditRequest,
    EPUBError,
    MediaContext,
    MetadataReplace,
    QueryRequest,
)
from epubkit.transaction import execute
from epubkit.validation import validate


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


def profile(book: Path) -> dict[str, object]:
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
            context = MediaContext(
                media_type="screen", width_px=800, height_px=1200, color_scheme="light"
            )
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
                    media_context=MediaContext(
                        media_type="screen",
                        width_px=800,
                        height_px=1200,
                        color_scheme="light",
                    ),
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
                "descriptor_coverage": (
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
                report["edit"] = {
                    "ok": edited.published,
                    "validated": edited.validated,
                    "baseline_exception": bool(
                        (edited.validation or {}).get("baseline_errors_preserved")
                    ),
                    "seconds": perf_counter() - start,
                }
        else:
            report["edit"] = {"skipped": "Protected publication or ambiguous title"}
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        report["edit"] = failure(exc)
    report["source_unchanged"] = path_digest(book) == digest
    if not report["source_unchanged"]:
        raise RuntimeError("Benchmark source changed")
    rss = getrusage(RUSAGE_SELF).ru_maxrss
    report["process_peak_rss_bytes"] = rss if sys.platform == "darwin" else rss * 1024
    return report


def main() -> None:
    book = Path(sys.argv[1])
    try:
        result = profile(book)
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile) as exc:
        result = {"sample": book.name, "profile": failure(exc)}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
