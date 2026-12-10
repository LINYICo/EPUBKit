from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest

from epubkit.book.archive import path_digest
from epubkit.engine import inspect_book, query_batch, query_book
from epubkit.models import EditRequest, EPUBError, MetadataReplace, QueryRequest
from epubkit.models.query import BatchQuery, QueryOptions
from epubkit.transaction import execute

CONTAINER = b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>'
PACKAGE = b'<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0"><metadata><dc:title>Old</dc:title><dc:creator>Author</dc:creator><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata><manifest/><spine/></package>'


@pytest.fixture
def book(tmp_path: Path) -> Path:
    path = tmp_path / "book.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("book.opf", PACKAGE)
        archive.writestr("text.xhtml", b"unchanged")
    return path


def edit_request(
    book: Path, output: Path, value: str = "New", expected: str = "Old"
) -> EditRequest:
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=[MetadataReplace(field="title", expected=expected, value=value)],
    )


def test_inspect(book: Path) -> None:
    result = inspect_book(book, True)
    assert result.version == "3.0"
    assert result.metadata["title"] == ["Old"]
    assert result.sha256 == path_digest(book)


def test_metadata_node_pagination(book: Path) -> None:
    request = QueryRequest(source=str(book), kind="metadata")
    result = query_book(request)
    assert len(result.nodes) == 4
    first = query_book(request.model_copy(update={"limit": 2}))
    second = query_book(request.model_copy(update={"offset": 2}))
    assert first.next_offset == 2 and second.next_offset is None
    assert first.nodes + second.nodes == result.nodes
    selected = query_book(request.model_copy(update={"path": result.nodes[1].path}))
    assert selected.nodes == result.nodes[1:2]
    empty = query_book(request.model_copy(update={"offset": 10}))
    assert not empty.nodes and empty.next_offset is None


def test_replace(book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    before = book.read_bytes()
    output = tmp_path / "output.epub"
    result = execute(edit_request(book, output))
    assert result.changed and result.validated
    assert book.read_bytes() == before
    assert inspect_book(output).metadata["title"] == ["New"]
    with ZipFile(output) as archive:
        assert archive.read("text.xhtml") == b"unchanged"


def test_failed_validation(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (False, {"messages": []})
    )
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="did not pass"):
        execute(edit_request(book, output))
    assert not output.exists()


def test_noop(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    result = execute(edit_request(book, output, value="Old"))
    assert not result.changed and not result.validated
    assert not output.exists()


def test_wrong_expected(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="exactly one"):
        execute(edit_request(book, output, expected="Wrong"))
    assert not output.exists()


def test_output_collision(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    output.write_bytes(b"existing")
    with pytest.raises(EPUBError, match="new file"):
        execute(edit_request(book, output))
    assert output.read_bytes() == b"existing"


def test_stale_source(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    plan = edit_request(book, output)
    book.write_bytes(book.read_bytes() + b"changed")
    actual = path_digest(book)
    with pytest.raises(EPUBError, match="SHA-256") as edit_error:
        execute(plan)
    with pytest.raises(EPUBError) as batch_error:
        query_batch(
            BatchQuery(
                operation="query.batch",
                source=str(book),
                source_sha256=plan.source_sha256,
                queries=[QueryOptions()],
            )
        )
    for failure in (edit_error, batch_error):
        assert failure.value.code == "STALE_SOURCE"
        assert failure.value.details == {
            "expected": plan.source_sha256,
            "actual": actual,
        }
    assert not output.exists() and path_digest(book) == actual


def test_ambiguous_target(book: Path, tmp_path: Path) -> None:
    replacement = PACKAGE.replace(
        b"<dc:title>Old</dc:title>", b"<dc:title>Old</dc:title>" * 2
    )
    with ZipFile(book, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("book.opf", replacement)
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="exactly one"):
        execute(edit_request(book, output))
    assert not output.exists()


def test_unsafe_archive(book: Path) -> None:
    with ZipFile(book, "a") as archive:
        archive.writestr("../outside.xhtml", b"unsafe")
    with pytest.raises(EPUBError, match="Unsafe ZIP member"):
        inspect_book(book)
