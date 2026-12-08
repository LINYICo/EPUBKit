import json
from pathlib import Path
from shutil import which
from zipfile import ZIP_STORED, ZipFile

import pytest
from typer.testing import CliRunner

from epubkit.book.archive import path_digest
from epubkit.book.package import etree
from epubkit.cli import app
from epubkit.engine import inspect_book, query_book
from epubkit.models import CreateChapter, CreateRequest, EPUBError, QueryRequest
from epubkit.tools.publication import create

XHTML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
    '<head><title>Second</title></head><body><h1>Second</h1>'
    '<p id="p1">猫 &amp; dog</p><p><a href="first.xhtml">First</a></p></body></html>'
)


def plan(tmp_path: Path, xhtml: str = XHTML) -> CreateRequest:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.xhtml"
    first.write_bytes("A & B\r\n<literal>\r\n\r\n猫".encode())
    second.write_bytes(xhtml.encode())
    return CreateRequest(
        operation="publication.create", output=str(tmp_path / "book.epub"),
        title="A & B", language="en", creators=["Author"],
        identifier="urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13",
        chapters=[
            CreateChapter(title="First", source=str(first), sha256=path_digest(first),
                          format="txt", filename="first.xhtml"),
            CreateChapter(title="Second", source=str(second), sha256=path_digest(second),
                          format="xhtml"),
        ],
    )


def assert_creation(request: CreateRequest) -> None:
    result = create(request)
    assert result.validated and result.changed and result.version == "3.0"
    path = Path(request.output)
    inspection = inspect_book(path)
    assert inspection.metadata["title"] == ["A & B"]
    assert inspection.metadata["creator"] == ["Author"]
    assert inspection.metadata["identifier"] == [request.identifier]
    spine = query_book(QueryRequest(source=str(path), kind="spine")).spine
    assert [item.resource for item in spine] == [
        "EPUB/text/first.xhtml", "EPUB/text/chapter-0002.xhtml",
    ]
    nav = query_book(QueryRequest(source=str(path), kind="navigation")).navigation
    assert [item.label for item in nav] == ["First", "Second"]
    with ZipFile(path) as archive:
        assert archive.infolist()[0].filename == "mimetype"
        assert archive.infolist()[0].compress_type == ZIP_STORED
        assert not any(name.endswith(".css") for name in archive.namelist())
        assert archive.read("EPUB/text/chapter-0002.xhtml") == XHTML.encode()
        root = etree.fromstring(archive.read("EPUB/text/first.xhtml"))
        assert root.xpath("//*[local-name()='p']/text()") == ["A & B", "<literal>", "猫"]
    assert all(path_digest(Path(chapter.source)) == chapter.sha256 for chapter in request.chapters)


def test_create(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    assert_creation(plan(tmp_path))


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_create_with_epubcheck(tmp_path: Path) -> None:
    assert_creation(plan(tmp_path))


def test_output_collision(tmp_path: Path) -> None:
    request = plan(tmp_path)
    output = Path(request.output)
    output.write_bytes(b"existing")
    with pytest.raises(EPUBError, match="new file"):
        create(request)
    assert output.read_bytes() == b"existing"


def test_duplicate_chapter(tmp_path: Path) -> None:
    request = plan(tmp_path)
    request.chapters[1] = request.chapters[1].model_copy(update={"filename": "FIRST.xhtml"})
    with pytest.raises(EPUBError, match="Duplicate chapter"):
        create(request)
    assert not Path(request.output).exists()


def test_stale_source(tmp_path: Path) -> None:
    request = plan(tmp_path)
    Path(request.chapters[0].source).write_text("Changed")
    with pytest.raises(EPUBError, match="source digest"):
        create(request)
    assert not Path(request.output).exists()


@pytest.mark.parametrize("markup", [
    '<img src="missing.png" alt="missing"/>',
    '<script>1</script>',
    '<a href="https://example.com">External</a>',
])
def test_unsafe_import(tmp_path: Path, markup: str) -> None:
    request = plan(tmp_path, XHTML.replace("</body>", markup + "</body>"))
    with pytest.raises(EPUBError, match="unresolved references"):
        create(request)
    assert not Path(request.output).exists()


def test_failed_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = plan(tmp_path)
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (False, {"messages": []}))
    with pytest.raises(EPUBError, match="did not pass"):
        create(request)
    assert not Path(request.output).exists()


def test_source_change_during_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = plan(tmp_path)

    def validate(path: Path) -> tuple[bool, dict[str, object]]:
        Path(request.chapters[0].source).write_text("Changed")
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.transaction.validate", validate)
    with pytest.raises(EPUBError, match="changed during creation"):
        create(request)
    assert not Path(request.output).exists()


def test_cli_creation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = plan(tmp_path)
    path = tmp_path / "request.json"
    path.write_text(request.model_dump_json())
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    runner = CliRunner()
    schema = runner.invoke(app, ["tools", "--schema"])
    assert schema.exit_code == 0
    assert "create_schema" in json.loads(schema.output)
    result = runner.invoke(app, ["execute", str(path)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["validated"]
