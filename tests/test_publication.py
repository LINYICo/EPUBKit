import json
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest
from PIL import Image
from typer.testing import CliRunner

from epubkit.book.archive import path_digest, read_xml
from epubkit.book.package import etree
from epubkit.cli import app
from epubkit.engine import inspect_book, query_book
from epubkit.models import (
    CreateChapter,
    CreateCover,
    CreateImage,
    CreateMetadata,
    CreateRequest,
    CreateStylesheet,
    EPUBError,
    ExportRequest,
    QueryRequest,
    Viewport,
)
from epubkit.publication.build import create
from epubkit.publication.export import export

XHTML = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
    "<head><title>Second</title></head><body><h1>Second</h1>"
    '<p id="p1">猫 &amp; dog</p><p><a href="first.xhtml">First</a></p></body></html>'
)


def plan(tmp_path: Path, xhtml: str = XHTML) -> CreateRequest:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.xhtml"
    first.write_bytes("A & B\r\n<literal>\r\n\r\n猫".encode())
    second.write_bytes(xhtml.encode())
    return CreateRequest(
        operation="publication.create",
        output=str(tmp_path / "book.epub"),
        title="A & B",
        language="en",
        creators=["Author"],
        identifier="urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13",
        chapters=[
            CreateChapter(
                title="First",
                source=str(first),
                sha256=path_digest(first),
                format="txt",
                filename="first.xhtml",
            ),
            CreateChapter(
                title="Second",
                source=str(second),
                sha256=path_digest(second),
                format="xhtml",
            ),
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
        "EPUB/text/first.xhtml",
        "EPUB/text/chapter-0002.xhtml",
    ]
    nav = query_book(QueryRequest(source=str(path), kind="navigation")).navigation
    assert [item.label for item in nav] == ["First", "Second"]
    with ZipFile(path) as archive:
        assert archive.infolist()[0].filename == "mimetype"
        assert archive.infolist()[0].compress_type == ZIP_STORED
        assert not any(name.endswith(".css") for name in archive.namelist())
        assert archive.read("EPUB/text/chapter-0002.xhtml") == XHTML.encode()
        root = etree.fromstring(archive.read("EPUB/text/first.xhtml"))
        assert root.xpath("//*[local-name()='p']/text()") == [
            "A & B",
            "<literal>",
            "猫",
        ]
    assert all(
        path_digest(Path(chapter.source)) == chapter.sha256
        for chapter in request.chapters
    )


def test_create(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_creation(plan(tmp_path))


@pytest.mark.epubcheck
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
    request.chapters[1] = request.chapters[1].model_copy(
        update={"filename": "FIRST.xhtml"}
    )
    with pytest.raises(EPUBError, match="Duplicate chapter"):
        create(request)
    assert not Path(request.output).exists()


def test_stale_source(tmp_path: Path) -> None:
    request = plan(tmp_path)
    chapter = request.chapters[0]
    source = Path(chapter.source)
    source.write_text("Changed")
    actual = path_digest(source)
    with pytest.raises(EPUBError, match="source digest") as failure:
        create(request)
    expected_details = {"expected": chapter.sha256, "actual": actual}
    assert failure.value.code == "STALE_SOURCE"
    assert failure.value.details == expected_details
    request_file = tmp_path / "request.json"
    request_file.write_text(request.model_dump_json(), encoding="utf-8")
    response = CliRunner().invoke(app, ["execute", str(request_file)])
    assert response.exit_code == 1
    payload = json.loads(response.stdout)
    assert payload["error"]["code"] == "STALE_SOURCE"
    assert payload["details"] == expected_details
    assert not Path(request.output).exists() and path_digest(source) == actual


@pytest.mark.parametrize(
    "markup",
    [
        '<img src="missing.png" alt="missing"/>',
        "<script>1</script>",
        '<img src="https://example.com/image.png" alt="Remote"/>',
        '<a href="javascript:alert(1)">Active link</a>',
        '<a href="file:///etc/passwd">Local file</a>',
        '<a href="https://:443">Missing host</a>',
        '<a href="https://example.com:bad">Invalid port</a>',
    ],
)
def test_unsafe_import(tmp_path: Path, markup: str) -> None:
    request = plan(tmp_path, XHTML.replace("</body>", markup + "</body>"))
    with pytest.raises(EPUBError, match="unresolved references"):
        create(request)
    assert not Path(request.output).exists()


@pytest.mark.parametrize(
    "href",
    [
        "https://example.com/page#note",
        "http://example.com",
        "mailto:a@example.com",
        "tel:123",
    ],
)
def test_create_preserves_external_hyperlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, href: str
) -> None:
    request = plan(
        tmp_path, XHTML.replace("</body>", f'<a href="{href}">Link</a></body>')
    )
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    result = create(request)
    assert result.validated
    with ZipFile(request.output) as archive:
        assert f'href="{href}"'.encode() in archive.read("EPUB/text/chapter-0002.xhtml")


@pytest.mark.epubcheck
def test_create_accessibility_metadata_and_external_link(tmp_path: Path) -> None:
    request = plan(
        tmp_path,
        XHTML.replace("</body>", '<a href="https://example.com">Link</a></body>'),
    )
    request.metadata = [
        CreateMetadata(field="schema:accessMode", value="textual"),
        CreateMetadata(field="schema:accessModeSufficient", value="textual"),
        CreateMetadata(
            field="schema:accessibilityFeature", value="structuralNavigation"
        ),
        CreateMetadata(field="schema:accessibilityHazard", value="none"),
        CreateMetadata(field="schema:accessibilitySummary", value="Text publication."),
    ]
    result = create(request)
    assert result.validated
    with ZipFile(request.output) as archive:
        root = etree.fromstring(archive.read("EPUB/book.opf"))
        for entry in request.metadata:
            assert root.xpath(
                "//*[local-name()='meta' and @property=$property]/text()",
                property=entry.field,
            ) == [entry.value]
        assert not root.xpath(
            "//*[local-name()='meta' and @property='dcterms:conformsTo']"
        )


@pytest.mark.epubcheck
def test_create_explicit_accessibility_claim(tmp_path: Path) -> None:
    request = plan(tmp_path)
    request.metadata = [
        CreateMetadata(
            field="dcterms:conformsTo",
            value="EPUB Accessibility 1.1 - WCAG 2.2 Level AA",
        ),
        CreateMetadata(field="a11y:certifiedBy", value="Test evaluator"),
        CreateMetadata(field="schema:accessMode", value="textual"),
        CreateMetadata(
            field="schema:accessibilityFeature", value="structuralNavigation"
        ),
        CreateMetadata(field="schema:accessibilityHazard", value="none"),
    ]
    result = create(request)
    assert result.validated
    with ZipFile(request.output) as archive:
        root = etree.fromstring(archive.read("EPUB/book.opf"))
        for entry in request.metadata:
            assert root.xpath(
                "//*[local-name()='meta' and @property=$property]/text()",
                property=entry.field,
            ) == [entry.value]


def test_failed_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = plan(tmp_path)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (False, {"messages": []})
    )
    with pytest.raises(EPUBError, match="did not pass"):
        create(request)
    assert not Path(request.output).exists()


def test_source_change_during_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    request = plan(tmp_path)

    def validate(path: Path) -> tuple[bool, dict[str, object]]:
        Path(request.chapters[0].source).write_text("Changed")
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validate)
    with pytest.raises(EPUBError, match="changed during creation"):
        create(request)
    assert not Path(request.output).exists()


def test_cli_creation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    request = plan(tmp_path)
    path = tmp_path / "request.json"
    path.write_text(request.model_dump_json())
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    runner = CliRunner()
    schema = runner.invoke(app, ["tools", "--schema"])
    assert schema.exit_code == 0
    assert "create_schema" in json.loads(schema.output)
    result = runner.invoke(app, ["execute", str(path)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["validated"]


def illustrated_plan(tmp_path: Path) -> CreateRequest:
    request = plan(tmp_path)
    source = tmp_path / "chapter.html"
    source.write_text(
        '<!doctype html><html lang="en"><head><title>HTML chapter</title></head>'
        "<body><p>Text &amp; 猫 <strong>bold</strong></p>"
        '<img src="../images/art.png" alt="Art"></body></html>',
        encoding="utf-8",
    )
    request.chapters[1] = CreateChapter(
        title="HTML chapter",
        source=str(source),
        sha256=path_digest(source),
        format="html",
    )
    picture = tmp_path / "art.png"
    buffer = BytesIO()
    with Image.new("RGB", (40, 60), "blue") as image:
        image.save(buffer, format="PNG")
    picture.write_bytes(buffer.getvalue())
    request.images = [
        CreateImage(
            source=str(picture), sha256=path_digest(picture), filename="art.png"
        )
    ]
    request.cover = CreateCover(filename="art.png", title="Cover", alt="Blue cover")
    return request


def assert_illustrated(request: CreateRequest) -> None:
    result = create(request)
    assert result.validated
    path = Path(request.output)
    cover = inspect_book(path, cover_digest=True).cover
    assert cover is not None and cover.sha256 == request.images[0].sha256
    spine = query_book(QueryRequest(source=str(path), kind="spine")).spine
    assert spine[0].resource == "EPUB/cover.xhtml"
    nav = query_book(QueryRequest(source=str(path), kind="navigation")).navigation
    assert [entry.label for entry in nav] == ["Cover", "First", "HTML chapter"]
    with ZipFile(path) as archive:
        assert (
            archive.read("EPUB/images/art.png")
            == Path(request.images[0].source).read_bytes()
        )
        assert b'src="images/art.png"' in archive.read("EPUB/cover.xhtml")
        root = etree.fromstring(archive.read("EPUB/text/chapter-0002.xhtml"))
        assert root.tag == "{http://www.w3.org/1999/xhtml}html"
        assert root.xpath("//*[local-name()='strong']/text()") == ["bold"]
        assert not any(name.endswith(".css") for name in archive.namelist())


def test_illustrated_creation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_illustrated(illustrated_plan(tmp_path))


@pytest.mark.epubcheck
def test_illustrated_with_epubcheck(tmp_path: Path) -> None:
    assert_illustrated(illustrated_plan(tmp_path))


def test_invalid_cover_image(tmp_path: Path) -> None:
    request = illustrated_plan(tmp_path)
    request.cover = CreateCover(filename="missing.png", title="Cover", alt="")
    with pytest.raises(EPUBError, match="imported image"):
        create(request)
    assert not Path(request.output).exists()


def test_image_type_mismatch(tmp_path: Path) -> None:
    request = illustrated_plan(tmp_path)
    request.images[0] = request.images[0].model_copy(update={"filename": "art.jpg"})
    with pytest.raises(EPUBError, match="image format"):
        create(request)
    assert not Path(request.output).exists()


def test_duplicate_image(tmp_path: Path) -> None:
    request = illustrated_plan(tmp_path)
    request.images.append(request.images[0])
    with pytest.raises(EPUBError, match="Duplicate image"):
        create(request)
    assert not Path(request.output).exists()


def test_stale_image(tmp_path: Path) -> None:
    request = illustrated_plan(tmp_path)
    image = request.images[0]
    source = Path(image.source)
    source.write_bytes(b"changed")
    actual = path_digest(source)
    with pytest.raises(EPUBError, match="Image source digest") as failure:
        create(request)
    assert failure.value.code == "STALE_SOURCE"
    assert failure.value.details == {"expected": image.sha256, "actual": actual}
    assert not Path(request.output).exists() and path_digest(source) == actual


def test_unsupported_html(tmp_path: Path) -> None:
    request = illustrated_plan(tmp_path)
    source = Path(request.chapters[1].source)
    source.write_text("<html><body><script>1</script></body></html>")
    request.chapters[1] = request.chapters[1].model_copy(
        update={"sha256": path_digest(source)}
    )
    with pytest.raises(EPUBError, match="Unsupported HTML element"):
        create(request)
    assert not Path(request.output).exists()


def styled_plan(tmp_path: Path) -> CreateRequest:
    request = illustrated_plan(tmp_path)
    source = Path(request.chapters[1].source)
    source.write_text(
        source.read_text().replace(
            "</head>",
            '<link rel="stylesheet" href="../styles/main.css"></head>',
        )
    )
    request.chapters[1] = request.chapters[1].model_copy(
        update={"sha256": path_digest(source)}
    )
    css = tmp_path / "main.css"
    css.write_text('p { color: black; background-image: url("../images/art.png"); }')
    request.stylesheets = [
        CreateStylesheet(source=str(css), sha256=path_digest(css), filename="main.css"),
    ]
    return request


def assert_styled(request: CreateRequest) -> None:
    result = create(request)
    assert result.validated
    with ZipFile(request.output) as archive:
        assert (
            archive.read("EPUB/styles/main.css")
            == Path(request.stylesheets[0].source).read_bytes()
        )
        assert b"../styles/main.css" in archive.read("EPUB/text/chapter-0002.xhtml")
    references = query_book(
        QueryRequest(
            source=request.output,
            kind="references",
            resource="EPUB/images/art.png",
        )
    )
    assert not references.issues
    assert any(ref.source == "EPUB/styles/main.css" for ref in references.references)


def test_stylesheet_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_styled(styled_plan(tmp_path))


@pytest.mark.epubcheck
def test_stylesheet_import_with_epubcheck(tmp_path: Path) -> None:
    assert_styled(styled_plan(tmp_path))


def test_stylesheet_external_import(tmp_path: Path) -> None:
    request = styled_plan(tmp_path)
    source = Path(request.stylesheets[0].source)
    source.write_text('@import "https://example.com/style.css";')
    request.stylesheets[0] = request.stylesheets[0].model_copy(
        update={"sha256": path_digest(source)}
    )
    with pytest.raises(EPUBError, match="unresolved references"):
        create(request)
    assert not Path(request.output).exists()


def exercise_fixed_json(tmp_path: Path) -> None:
    request = plan(tmp_path)
    request.layout = "pre-paginated"
    content = tmp_path / "blocks.json"
    content.write_text(
        json.dumps(
            {
                "blocks": [
                    {"tag": "h1", "text": "Chapter"},
                    {"tag": "p", "text": "猫 & dog"},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    request.chapters[0] = CreateChapter(
        title="First",
        source=str(content),
        sha256=path_digest(content),
        format="json",
        filename="first.xhtml",
        viewport=Viewport(width=800, height=1200),
    )
    request.chapters[1].viewport = Viewport(width=900, height=1200)
    request.chapters[1].nav_depth = 1
    result = create(request)
    assert result.validated and result.published
    output = Path(request.output)
    entries = query_book(QueryRequest(source=str(output), kind="navigation")).navigation
    assert [(row.label, row.depth) for row in entries] == [("First", 0), ("Second", 1)]
    with ZipFile(output) as archive:
        assert b'rendition:layout">pre-paginated' in archive.read("EPUB/book.opf")
        assert b"width=800, height=1200" in archive.read("EPUB/text/first.xhtml")
        assert "猫 &amp; dog" in archive.read("EPUB/text/first.xhtml").decode()
        assert b"width=900, height=1200" in archive.read("EPUB/text/chapter-0002.xhtml")


def test_fixed_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    exercise_fixed_json(tmp_path)


@pytest.mark.epubcheck
def test_fixed_json_with_epubcheck(tmp_path: Path) -> None:
    exercise_fixed_json(tmp_path)


def test_invalid_fixed_layout(tmp_path: Path) -> None:
    request = plan(tmp_path)
    request.layout = "pre-paginated"
    with pytest.raises(EPUBError, match="explicit viewports"):
        create(request)
    assert not Path(request.output).exists()


def test_invalid_navigation_depth(tmp_path: Path) -> None:
    request = plan(tmp_path)
    request.chapters[1].nav_depth = 2
    with pytest.raises(EPUBError, match="depth"):
        create(request)
    assert not Path(request.output).exists()


def test_content_exports(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    request = plan(tmp_path)
    create(request)
    book = Path(request.output)
    original = path_digest(book)
    resource = "EPUB/text/chapter-0002.xhtml"
    for fmt in ("txt", "html", "xhtml", "json"):
        output = tmp_path / ("export." + fmt)
        exported = export(
            ExportRequest.model_validate(
                {
                    "operation": "publication.export",
                    "source": str(book),
                    "source_sha256": original,
                    "format": fmt,
                    "output": str(output),
                    "resource": resource if fmt in {"html", "xhtml"} else None,
                }
            )
        )
        assert (
            exported.published
            and exported.losses
            and path_digest(output) == exported.output_sha256
        )
        data = output.read_bytes()
        if fmt == "txt":
            assert "猫 & dog" in data.decode()
        elif fmt == "html":
            assert data.startswith(b"<!DOCTYPE html>")
        elif fmt == "xhtml":
            assert data == XHTML.encode()
        else:
            assert len(json.loads(data)["chapters"]) == 2
        with pytest.raises(EPUBError, match="new file"):
            export(
                ExportRequest.model_validate(
                    {
                        "operation": "publication.export",
                        "source": str(book),
                        "source_sha256": original,
                        "format": fmt,
                        "output": str(output),
                        "resource": resource,
                    }
                )
            )
    assert path_digest(book) == original


def test_xhtml_export_reads_member_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    request = plan(tmp_path)
    create(request)
    source = Path(request.output)
    resource = "EPUB/text/chapter-0002.xhtml"
    calls: list[str] = []

    def counted(archive: ZipFile, name: str) -> bytes:
        calls.append(name)
        return read_xml(archive, name)

    monkeypatch.setattr("epubkit.publication.export.read_xml", counted)
    output = tmp_path / "chapter.xhtml"
    export(
        ExportRequest(
            operation="publication.export",
            source=str(source),
            source_sha256=path_digest(source),
            output=str(output),
            format="xhtml",
            resource=resource,
        )
    )
    assert calls == [resource]
    assert output.read_bytes() == XHTML.encode()


@pytest.mark.parametrize("unsafe", [False, True])
def test_color_variable_reference_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unsafe: bool
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    request = plan(tmp_path)
    css = tmp_path / "style.css"
    css.write_text(
        "p { --ink: #123456; "
        + ("background-image" if unsafe else "color")
        + ": var(--ink); }",
        encoding="utf-8",
    )
    request.stylesheets = [
        CreateStylesheet(source=str(css), sha256=path_digest(css), filename="style.css")
    ]
    if unsafe:
        with pytest.raises(EPUBError, match="unresolved references"):
            create(request)
        assert not Path(request.output).exists()
    else:
        assert create(request).validated


def test_cli_reports_only_selected_contract(tmp_path: Path) -> None:
    request = plan(tmp_path).model_dump()
    request["layout"] = "pre-paginated"
    request["chapters"][0]["viewport"] = {"width": 0, "height": 600}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(request), encoding="utf-8")
    result = CliRunner().invoke(app, ["execute", str(path)])
    assert result.exit_code == 1
    error = json.loads(result.stdout)["error"]
    assert "chapters.0.viewport.width" in error["message"]
    assert "DraftEdit" not in error["message"]
    assert len(result.stdout) < 2000
