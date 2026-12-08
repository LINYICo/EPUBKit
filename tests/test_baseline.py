from pathlib import Path
from zipfile import ZipFile

import pytest

from epubkit.models import EPUBError
from epubkit.validation import compare_existing_errors


def report(
    path: str = "EPUB/chapter.xhtml", message: str = "Existing problem",
    severity: str = "ERROR", version: str = "5.4.0", count: int = 1,
) -> dict[str, object]:
    return {
        "exit_code": 1,
        "report": {
            "checker": {"checkerVersion": version},
            "messages": [
                {"ID": "TEST-001", "severity": severity, "message": message,
                 "locations": [{"path": path, "line": 1, "column": 1}]}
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


@pytest.mark.parametrize("candidate_report", [
    report(message="New problem"), report(severity="FATAL"), report(severity="UNKNOWN"),
    report(version="different"), report(count=2), report(path="/unknown/path"),
])
def test_unsafe_baseline(books: tuple[Path, Path], candidate_report: dict[str, object]) -> None:
    with pytest.raises(EPUBError):
        compare_existing_errors(*books, report(), candidate_report)


def test_changed_error_resource(books: tuple[Path, Path]) -> None:
    source, candidate = books
    with ZipFile(candidate, "w") as archive:
        archive.writestr("EPUB/chapter.xhtml", b"changed")
    with pytest.raises(EPUBError, match="changed or unknown resource"):
        compare_existing_errors(source, candidate, report(), report())
