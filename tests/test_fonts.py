from io import BytesIO
from pathlib import Path
from shutil import which
from zipfile import ZIP_STORED, ZipFile

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont

from epubkit.book.archive import path_digest
from epubkit.engine import query_book
from epubkit.models import EditRequest, EPUBError, FontSubset, QueryRequest
from epubkit.tools.fonts import inspect_font
from epubkit.transaction import execute
from epubkit.validation import validate

FONT = "OPS/fonts/test.ttf"
CHAPTER = "OPS/chapter.xhtml"
CONTAINER = (
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/>'
    '</rootfiles></container>'
)
PACKAGE = (
    '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'version="3.0" unique-identifier="uid" xml:lang="en">'
    '<metadata><dc:identifier id="uid">urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13</dc:identifier>'
    '<dc:title>Book</dc:title><dc:language>en</dc:language>'
    '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>'
    '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
    '<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="css" href="style.css" media-type="text/css"/>'
    '<item id="font" href="fonts/test.ttf" media-type="font/ttf"/></manifest>'
    '<spine><itemref idref="chapter"/></spine></package>'
)
NAV = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
    'xml:lang="en" lang="en"><head><title>Contents</title></head><body>'
    '<nav epub:type="toc"><h1>Contents</h1><ol><li><a href="chapter.xhtml">Chapter</a></li>'
    '</ol></nav></body></html>'
)
XHTML = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">'
    '<head><title>Chapter</title><link rel="stylesheet" href="style.css"/></head>'
    '<body><h1>Chapter</h1><p>ABC 猫 é</p></body></html>'
)
CSS = '@font-face { font-family: Test; src: url("fonts/test.ttf"); } p { font-family: Test; }'


def synthetic_font(fs_type: int = 0) -> bytes:
    codepoints = sorted(set(range(32, 127)) | set(range(0x4e00, 0x5200)) | {0x732b, 0xe9, 0x301})
    mapping = {point: f"uni{point:04X}" for point in codepoints}
    names = [".notdef", *mapping.values()]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap(mapping)
    glyphs = {}
    for name in names:
        pen = TTGlyphPen(None)
        pen.moveTo((20, 0))
        pen.lineTo((400, 0))
        pen.lineTo((400, 600))
        pen.lineTo((20, 600))
        pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (500, 20) for name in names})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({
        "familyName": "EPUBKit Test", "styleName": "Regular",
        "uniqueFontIdentifier": "EPUBKit Test Regular", "fullName": "EPUBKit Test Regular",
        "psName": "EPUBKitTest-Regular", "licenseDescription": "Synthetic test font",
    })
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800,
                     usWinDescent=200, fsType=fs_type)
    builder.setupPost()
    output = BytesIO()
    builder.save(output)
    return output.getvalue()


def make_book(path: Path, fs_type: int = 0, chapter: str = XHTML) -> Path:
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", PACKAGE)
        archive.writestr("OPS/nav.xhtml", NAV)
        archive.writestr(CHAPTER, chapter)
        archive.writestr("OPS/style.css", CSS)
        archive.writestr(FONT, synthetic_font(fs_type))
    return path


@pytest.fixture
def book(tmp_path: Path) -> Path:
    return make_book(tmp_path / "source.epub")


def plan(book: Path, output: Path, extra: str = "一") -> EditRequest:
    row = query_book(QueryRequest(source=str(book), kind="fonts", resource=FONT)).fonts[0]
    return EditRequest(
        source=str(book), output=str(output), source_sha256=path_digest(book),
        operations=[FontSubset(
            operation="font.subset", resource=FONT, expected_sha256=row.sha256,
            retain_text=extra, license_confirmed=True,
        )],
    )


def test_font_query(book: Path) -> None:
    result = query_book(QueryRequest(source=str(book), kind="fonts", characters="A猫🙂"))
    assert not result.issues
    row = result.fonts[0]
    assert row.family == "EPUBKit Test"
    assert row.format == "ttf" and row.fs_type == 0
    assert row.covered_characters == 2 and row.missing_characters == ["🙂"]
    assert row.subset_supported


def assert_subset(book: Path, output: Path) -> None:
    before = path_digest(book)
    result = execute(plan(book, output))
    assert result.validated
    change = result.changes[0]
    assert change.before_bytes is not None and change.after_bytes is not None
    assert change.after_bytes < change.before_bytes
    assert path_digest(book) == before
    result = query_book(QueryRequest(source=str(output), kind="fonts", characters="ABC猫é一丁"))
    row = result.fonts[0]
    assert row.missing_characters == ["丁"]
    with ZipFile(output) as archive:
        assert archive.read(CHAPTER) == XHTML.encode()
        assert archive.read("OPS/style.css") == CSS.encode()


def test_subset(book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    assert_subset(book, tmp_path / "output.epub")


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_subset_with_epubcheck(book: Path, tmp_path: Path) -> None:
    accepted, report = validate(book)
    assert accepted, report
    assert_subset(book, tmp_path / "output.epub")


@pytest.mark.parametrize("fs_type", [2, 4, 256, 512])
def test_restricted_font(tmp_path: Path, fs_type: int) -> None:
    book = make_book(tmp_path / "source.epub", fs_type)
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="embedding permissions"):
        execute(plan(book, output))
    assert not output.exists()


def test_stale_font(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    request = plan(book, output)
    request.operations[0] = request.operations[0].model_copy(update={"expected_sha256": "0" * 64})
    with pytest.raises(EPUBError, match="Font digest"):
        execute(request)
    assert not output.exists()


def test_dynamic_content_blocks_subset(tmp_path: Path) -> None:
    book = make_book(tmp_path / "source.epub", chapter=XHTML.replace("</body>", "<script>1</script></body>"))
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="Unresolved publication references"):
        execute(plan(book, output))
    assert not output.exists()


@pytest.mark.parametrize("flavor", ["woff", "woff2"])
def test_webfont_inspection(flavor: str) -> None:
    data = BytesIO()
    with TTFont(BytesIO(synthetic_font())) as font:
        font.flavor = flavor
        font.save(data)
    result = inspect_font("font." + flavor, "font/" + flavor, data.getvalue(), "A猫")
    assert result.format == flavor
    assert result.covered_characters == 2
    assert not result.missing_characters
