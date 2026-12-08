from pathlib import Path
from zipfile import ZipFile, ZIP_STORED

import pytest

from epubkit.book.archive import path_digest
from epubkit.engine import inspect_book
from epubkit.models import EditRequest, EPUBError, MetadataReplace
from epubkit.transaction import execute

CONTAINER = b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>'
PACKAGE = b'<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0"><metadata><dc:title>Old</dc:title><dc:creator>Author</dc:creator></metadata><manifest/><spine/></package>'


@pytest.fixture
def book(tmp_path: Path) -> Path:
    path = tmp_path / "book.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("book.opf", PACKAGE)
        archive.writestr("text.xhtml", b"unchanged")
    return path


def request(book: Path, output: Path, value: str = "New", expected: str = "Old") -> EditRequest:
    return EditRequest(
        source=str(book), output=str(output), source_sha256=path_digest(book),
        operations=[MetadataReplace(field="title", expected=expected, value=value)],
    )


def test_inspect(book: Path) -> None:
    result = inspect_book(book, True)
    assert result.version == "2.0"
    assert result.metadata["title"] == ["Old"]
    assert result.sha256 == path_digest(book)


def test_replace(book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    before = book.read_bytes()
    output = tmp_path / "output.epub"
    result = execute(request(book, output))
    assert result.changed and result.validated
    assert book.read_bytes() == before
    assert inspect_book(output).metadata["title"] == ["New"]
    with ZipFile(output) as archive:
        assert archive.read("text.xhtml") == b"unchanged"


def test_failed_validation(book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (False, {"messages": []}))
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="did not pass"):
        execute(request(book, output))
    assert not output.exists()


def test_noop(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    result = execute(request(book, output, value="Old"))
    assert not result.changed and not result.validated
    assert not output.exists()


def test_wrong_expected(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="exactly one"):
        execute(request(book, output, expected="Wrong"))
    assert not output.exists()


def test_output_collision(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    output.write_bytes(b"existing")
    with pytest.raises(EPUBError, match="new file"):
        execute(request(book, output))
    assert output.read_bytes() == b"existing"
