from pathlib import Path
from zipfile import ZipFile

import pytest

from epubkit.book.archive import path_digest, write_candidate
from epubkit.models import (
    CreateChapter,
    CreateRequest,
    EditRequest,
    EPUBError,
    MetadataReplace,
)
from epubkit.publication.build import create
from epubkit.transaction import execute
from epubkit.validation import compare_existing_errors, validate


def report(
    path: str = "EPUB/chapter.xhtml",
    message: str = "Existing problem",
    severity: str = "ERROR",
    version: str = "5.4.0",
    count: int = 1,
) -> dict[str, object]:
    return {
        "exit_code": 1,
        "report": {
            "checker": {"checkerVersion": version},
            "messages": [
                {
                    "ID": "TEST-001",
                    "severity": severity,
                    "message": message,
                    "locations": [{"path": path, "line": 1, "column": 1}],
                }
                for _ in range(count)
            ],
        },
    }


@pytest.fixture
def books(tmp_path: Path) -> tuple[Path, Path]:
    source, candidate = tmp_path / "source.epub", tmp_path / "candidate.epub"
    for path in (source, candidate):
        with ZipFile(path, "w") as archive:
            archive.writestr("EPUB/chapter.xhtml", b"unchanged")
    return source, candidate


def test_same_error(books: tuple[Path, Path]) -> None:
    source, candidate = books
    result = compare_existing_errors(source, candidate, report(), report())
    assert result["baseline_errors_preserved"] is True


@pytest.mark.parametrize(
    "candidate_report",
    [
        report(message="New problem"),
        report(severity="FATAL"),
        report(severity="UNKNOWN"),
        report(version="5.4.1"),
        report(count=2),
        report(path="/unknown/path"),
    ],
)
def test_unsafe_baseline(
    books: tuple[Path, Path], candidate_report: dict[str, object]
) -> None:
    with pytest.raises(EPUBError) as error:
        compare_existing_errors(*books, report(), candidate_report)
    assert error.value.code == "VALIDATION_FAILED"


def test_changed_error_resource(books: tuple[Path, Path]) -> None:
    source, candidate = books
    with ZipFile(candidate, "w") as archive:
        archive.writestr("EPUB/chapter.xhtml", b"changed")
    with pytest.raises(EPUBError, match="changed or unknown resource"):
        compare_existing_errors(source, candidate, report(), report())


@pytest.mark.epubcheck
def test_real_epubcheck_baseline(tmp_path: Path) -> None:
    text = tmp_path / "chapter.txt"
    text.write_text("Chapter text", encoding="utf-8")
    good = tmp_path / "valid.epub"
    create(
        CreateRequest(
            operation="publication.create",
            output=str(good),
            title="Book",
            language="en",
            chapters=[
                CreateChapter(
                    title="Chapter",
                    source=str(text),
                    sha256=path_digest(text),
                    format="txt",
                )
            ],
        )
    )
    source = tmp_path / "invalid.epub"
    resource = "EPUB/text/chapter-0001.xhtml"
    with ZipFile(good) as archive:
        content = archive.read(resource).replace(
            b"<p>", b'<p invalid-test-attribute="x">', 1
        )
        write_candidate(archive, source, {resource: content})
    accepted, original_report = validate(source)
    assert not accepted, original_report
    output = tmp_path / "edited.epub"
    request = EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source),
        operations=[MetadataReplace(field="title", expected="Book", value="New title")],
    )
    with pytest.raises(EPUBError, match="did not pass"):
        execute(request)
    assert not output.exists()
    request.allow_existing_errors = True
    result = execute(request)
    assert result.published and not result.validated
    assert (
        result.validation is not None
        and result.validation["baseline_errors_preserved"] is True
    )
    assert path_digest(source) == request.source_sha256
    with ZipFile(output) as archive:
        assert archive.read(resource) == content


def test_truncated_diagnostics(books: tuple[Path, Path]) -> None:
    candidate = report()
    payload = candidate["report"]
    assert isinstance(payload, dict)
    payload["messages"][0]["additionalLocations"] = 1
    with pytest.raises(EPUBError, match="cannot be safely matched"):
        compare_existing_errors(*books, report(), candidate)


@pytest.mark.parametrize("counts", [{"nError": 2}, {"nFatal": 1}, {"nError": True}])
def test_inconsistent_baseline_error_summary(
    books: tuple[Path, Path], counts: dict
) -> None:
    candidate = report()
    payload = candidate["report"]
    assert isinstance(payload, dict)
    payload["checker"].update(counts)
    with pytest.raises(EPUBError) as error:
        compare_existing_errors(*books, report(), candidate)
    assert error.value.code == "VALIDATION_FAILED"


def test_baseline_error_counts_with_multiple_locations(
    books: tuple[Path, Path],
) -> None:
    original = report()
    payload = original["report"]
    assert isinstance(payload, dict)
    payload["checker"].update(nError=2, nFatal=0)
    payload["messages"][0]["locations"].append(
        {"path": "EPUB/chapter.xhtml", "line": 2, "column": 1}
    )
    assert compare_existing_errors(*books, original, original)[
        "baseline_errors_preserved"
    ]
