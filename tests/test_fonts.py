from hashlib import sha1, sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.otlLib.builder import buildStatTable
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.TupleVariation import TupleVariation

from epubkit.book.archive import path_digest, write_candidate
from epubkit.engine import query_batch, query_book
from epubkit.models import (
    EditRequest,
    EPUBError,
    FontDeobfuscate,
    FontEmbed,
    FontReplace,
    QueryRequest,
)
from epubkit.models.query import BatchQuery, QueryOptions
from epubkit.tools.fonts.core import convert_font, inspect_font
from epubkit.transaction import execute
from epubkit.validation import validate

FONT = "OPS/fonts/test.ttf"
CHAPTER = "OPS/chapter.xhtml"
CONTAINER = (
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)
PACKAGE = (
    '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'version="3.0" unique-identifier="uid" xml:lang="en">'
    '<metadata><dc:identifier id="uid">urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13</dc:identifier>'
    "<dc:title>Book</dc:title><dc:language>en</dc:language>"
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
    "</ol></nav></body></html>"
)
XHTML = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">'
    '<head><title>Chapter</title><link rel="stylesheet" href="style.css"/></head>'
    "<body><h1>Chapter</h1><p>ABC 猫 é</p></body></html>"
)
CSS = '@font-face { font-family: Test; src: url("fonts/test.ttf"); } p { font-family: Test; }'


def synthetic_font(fs_type: int = 0) -> bytes:
    codepoints = sorted(
        set(range(32, 127)) | set(range(0x4E00, 0x5200)) | {0x732B, 0xE9, 0x301}
    )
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
    builder.setupNameTable(
        {
            "familyName": "EPUBKit Test",
            "styleName": "Regular",
            "uniqueFontIdentifier": "EPUBKit Test Regular",
            "fullName": "EPUBKit Test Regular",
            "psName": "EPUBKitTest-Regular",
            "licenseDescription": "Synthetic test font",
        }
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        usWinAscent=800,
        usWinDescent=200,
        fsType=fs_type,
    )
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


def test_font_query(book: Path) -> None:
    result = query_book(
        QueryRequest(source=str(book), kind="fonts", characters="A猫🙂")
    )
    assert not result.issues
    row = result.fonts[0]
    assert row.family == "EPUBKit Test"
    assert row.format == "ttf" and row.fs_type == 0
    assert row.covered_characters == 2 and row.missing_characters == ["🙂"]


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


def replacement_file(
    tmp_path: Path, *, remove_character: bool = False, fs_type: int = 0
) -> Path:
    path = tmp_path / "replacement.ttf"
    with TTFont(BytesIO(synthetic_font(fs_type))) as font:
        font["name"].setName("Replacement", 1, 3, 1, 0x409)
        if remove_character:
            for table in font["cmap"].tables:
                table.cmap.pop(ord("猫"), None)
        font.save(path)
    return path


def replacement_plan(book: Path, output: Path, font: Path) -> EditRequest:
    row = query_book(QueryRequest(source=str(book), kind="fonts", resource=FONT)).fonts[
        0
    ]
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=[
            FontReplace(
                operation="font.replace",
                resource=FONT,
                expected_sha256=row.sha256,
                font=str(font),
                font_sha256=path_digest(font),
                license_confirmed=True,
            )
        ],
    )


def test_font_replacement(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    font = replacement_file(tmp_path)
    output = tmp_path / "replaced.epub"
    before = path_digest(book)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    result = execute(replacement_plan(book, output, font))
    assert result.validated and result.changes[0].field == "font.replace"
    assert path_digest(book) == before
    with ZipFile(output) as archive:
        assert archive.read(FONT) == font.read_bytes()
        assert archive.read("OPS/style.css") == CSS.encode()
        assert archive.read(CHAPTER) == XHTML.encode()


def test_replacement_rejects_missing_glyph(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "replaced.epub"
    with pytest.raises(EPUBError, match="original Unicode coverage"):
        execute(
            replacement_plan(
                book, output, replacement_file(tmp_path, remove_character=True)
            )
        )
    assert not output.exists()


def test_replacement_rejects_restricted_font(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "replaced.epub"
    with pytest.raises(EPUBError, match="embedding permissions"):
        execute(replacement_plan(book, output, replacement_file(tmp_path, fs_type=2)))
    assert not output.exists()


@pytest.mark.parametrize("flavor", ["woff", "woff2"])
def test_font_conversion(flavor: str) -> None:
    original = synthetic_font()
    converted = convert_font(original, flavor)
    restored = convert_font(converted, "ttf")
    with TTFont(BytesIO(original)) as first, TTFont(BytesIO(restored)) as last:
        first_cmap = first.getBestCmap()
        last_cmap = last.getBestCmap()
        assert first_cmap is not None and last_cmap is not None
        assert first_cmap.keys() == last_cmap.keys()
        assert len(first.getGlyphOrder()) == len(last.getGlyphOrder())


def embed_plan(book: Path, output: Path, font: Path) -> EditRequest:
    page = query_book(
        QueryRequest(
            source=str(book),
            kind="resources",
            resource="OPS/style.css",
            include_digest=True,
        )
    )
    stylesheet_digest = page.resources[0].sha256
    assert stylesheet_digest is not None
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=[
            FontEmbed(
                operation="font.embed",
                resource="OPS/fonts/new font.woff2",
                id="new-font",
                font=str(font),
                font_sha256=path_digest(font),
                format="woff2",
                stylesheet="OPS/style.css",
                stylesheet_sha256=stylesheet_digest,
                family="New Family",
                weight=400,
                style="normal",
                license_confirmed=True,
            )
        ],
    )


def assert_embed(book: Path, tmp_path: Path) -> None:
    before = path_digest(book)
    font = replacement_file(tmp_path)
    output = tmp_path / "embedded.epub"
    result = execute(embed_plan(book, output, font))
    assert result.validated
    assert path_digest(book) == before
    resource = "OPS/fonts/new font.woff2"
    row = query_book(
        QueryRequest(
            source=str(output),
            kind="fonts",
            resource=resource,
            characters="ABC猫",
        )
    ).fonts[0]
    assert row.format == "woff2" and not row.missing_characters
    with ZipFile(book) as original, ZipFile(output) as archive:
        assert archive.read(CHAPTER) == original.read(CHAPTER)
        assert archive.read(FONT) == original.read(FONT)
        data = archive.read("OPS/style.css")
        assert data.startswith(CSS.encode())
        assert b'url("fonts/new%20font.woff2")' in data
        assert b'font-family: "New Family"' in data


@pytest.mark.epubcheck
def test_embed_with_epubcheck(book: Path, tmp_path: Path) -> None:
    accepted, report = validate(book)
    assert accepted, report
    assert_embed(book, tmp_path)


def test_embed_id_collision(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "embedded.epub"
    request = embed_plan(book, output, replacement_file(tmp_path))
    request.operations[0] = request.operations[0].model_copy(update={"id": "font"})
    with pytest.raises(EPUBError, match="ID already exists"):
        execute(request)
    assert not output.exists()


def test_embed_stale_stylesheet(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "embedded.epub"
    request = embed_plan(book, output, replacement_file(tmp_path))
    request.operations[0] = request.operations[0].model_copy(
        update={"stylesheet_sha256": "0" * 64}
    )
    with pytest.raises(EPUBError, match="Stylesheet digest"):
        execute(request)
    assert not output.exists()


def obfuscated_book(
    book: Path, output: Path, *, algorithm: str = "http://www.idpf.org/2008/embedding"
) -> tuple[bytes, bytes, bytes]:
    with ZipFile(book) as archive:
        original = archive.read(FONT)
        key = sha1(
            b"urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13", usedforsecurity=False
        ).digest()
        encoded = (
            bytes(value ^ key[i % 20] for i, value in enumerate(original[:1040]))
            + original[1040:]
        )
        xml = (
            '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData>'
            f'<enc:EncryptionMethod Algorithm="{algorithm}"/>'
            f'<enc:CipherData><enc:CipherReference URI="{FONT}"/></enc:CipherData>'
            "</enc:EncryptedData></encryption>"
        ).encode()
        write_candidate(
            archive, output, {FONT: encoded}, additions={"META-INF/encryption.xml": xml}
        )
    return original, encoded, xml


@pytest.mark.epubcheck
def test_idpf_obfuscation(book: Path, tmp_path: Path) -> None:
    source, output = tmp_path / "obfuscated.epub", tmp_path / "decoded.epub"
    original, encoded, xml = obfuscated_book(book, source)
    before = path_digest(source)
    result = query_book(
        QueryRequest(source=str(source), kind="fonts", characters="A猫")
    )
    assert not result.issues and result.fonts[0].obfuscation == "idpf"
    assert result.fonts[0].sha256 == sha256(encoded).hexdigest()
    assert result.encryption_sha256 == sha256(xml).hexdigest()
    plan = EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=before,
        operations=[
            FontDeobfuscate(
                operation="font.deobfuscate",
                encryption_sha256=sha256(xml).hexdigest(),
                fonts={FONT: sha256(encoded).hexdigest()},
                license_confirmed=True,
            )
        ],
    )
    result_edit = execute(plan)
    assert result_edit.validated and path_digest(source) == before
    with ZipFile(output) as archive:
        assert "META-INF/encryption.xml" not in archive.namelist()
        assert archive.read(FONT) == original


def test_unknown_encryption_rejected(book: Path, tmp_path: Path) -> None:
    source, output = tmp_path / "unknown.epub", tmp_path / "decoded.epub"
    _, encoded, xml = obfuscated_book(
        book, source, algorithm="http://www.w3.org/2001/04/xmlenc#aes128-cbc"
    )
    with pytest.raises(EPUBError, match="Only standard IDPF"):
        execute(
            EditRequest(
                source=str(source),
                output=str(output),
                source_sha256=path_digest(source),
                operations=[
                    FontDeobfuscate(
                        operation="font.deobfuscate",
                        encryption_sha256=sha256(xml).hexdigest(),
                        fonts={FONT: sha256(encoded).hexdigest()},
                        license_confirmed=True,
                    )
                ],
            )
        )
    assert not output.exists()


def test_font_internal_style_metadata() -> None:
    row = inspect_font(FONT, "font/ttf", synthetic_font(), None)
    assert row.weight == 400
    assert row.width_class == 5
    assert row.italic is False


def synthetic_cff(fs_type: int = 0) -> bytes:
    points = sorted(
        set(range(32, 127)) | set(range(0x4E00, 0x5200)) | {0x732B, 0xE9, 0x301}
    )
    mapping = {point: f"uni{point:04X}" for point in points}
    names = [".notdef", *mapping.values()]
    builder = FontBuilder(1000, isTTF=False)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap(mapping)
    strings = {}
    for name in names:
        pen = T2CharStringPen(500, None)
        pen.moveTo((20, 0))
        pen.lineTo((400, 0))
        pen.curveTo((500, 300), (400, 600), (20, 600))
        pen.closePath()
        strings[name] = pen.getCharString()
    builder.setupCFF(
        "EPUBKitCFF-Regular",
        {"FullName": "EPUBKit CFF Regular", "FamilyName": "EPUBKit CFF"},
        strings,
        {},
    )
    builder.setupHorizontalMetrics({name: (500, 20) for name in names})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable(
        {
            "familyName": "EPUBKit CFF",
            "styleName": "Regular",
            "uniqueFontIdentifier": "EPUBKit CFF Regular",
            "fullName": "EPUBKit CFF Regular",
            "psName": "EPUBKitCFF-Regular",
            "licenseDescription": "Synthetic test font",
        }
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        usWinAscent=800,
        usWinDescent=200,
        fsType=fs_type,
    )
    builder.setupPost()
    output = BytesIO()
    builder.save(output)
    return output.getvalue()


def test_cff_inspection() -> None:
    row = inspect_font("test.otf", "font/otf", synthetic_cff(), None)
    assert row.outline == "cff"


def synthetic_variable() -> bytes:
    with TTFont(BytesIO(synthetic_font())) as font:
        builder = FontBuilder(font=font)
        builder.setupFvar(
            [
                ("wght", 100, 400, 900, "Weight"),
                ("wdth", 75, 100, 125, "Width"),
            ],
            [
                {
                    "location": {"wght": 700, "wdth": 100},
                    "stylename": "Bold",
                    "postscriptfontname": "EPUBKitTest-Bold",
                }
            ],
        )
        glyph = (font.getBestCmap() or {})[ord("A")]
        variations = {name: [] for name in font.getGlyphOrder()}
        variations[glyph] = [
            TupleVariation(
                {"wght": (0, 1, 1)},
                [(0, 0), (80, 0), (80, 0), (0, 0)] + [(0, 0)] * 4,
            )
        ]
        builder.setupGvar(variations)
        buildStatTable(
            font,
            [
                {
                    "tag": "wght",
                    "name": "Weight",
                    "values": [
                        {"value": 400, "name": "Regular", "flags": 2},
                        {"value": 700, "name": "Bold"},
                    ],
                },
                {
                    "tag": "wdth",
                    "name": "Width",
                    "values": [{"value": 100, "name": "Normal", "flags": 2}],
                },
            ],
        )
        output = BytesIO()
        font.save(output)
        return output.getvalue()


def test_variable_axis_metadata() -> None:
    row = inspect_font("variable.ttf", "font/ttf", synthetic_variable(), "A猫")
    assert row.outline == "truetype" and row.variable
    assert row.covered_characters == 2
    assert [
        (axis.tag, axis.minimum, axis.default, axis.maximum) for axis in row.axes
    ] == [("wght", 100, 400, 900), ("wdth", 75, 100, 125)]
    assert row.axes[0].name == "Weight"
    assert row.instances[0].name == "Bold"
    assert row.instances[0].coordinates == {"wght": 700, "wdth": 100}
    assert row.instances[0].postscript_name == "EPUBKitTest-Bold"


def test_draft_font_and_metadata_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from epubkit.draft import (
        DraftAssetPut,
        DraftChapterPut,
        DraftCreate,
        DraftEdit,
        DraftMetadata,
        DraftPublish,
        DraftQuery,
        create_draft,
        edit_draft,
        publish_draft,
        query_draft,
    )
    from epubkit.models import CreateChapter, CreateFont, CreateMetadata

    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = tmp_path / "book.epubkit"
    font = tmp_path / "test.ttf"
    font.write_bytes(synthetic_font())
    chapter = tmp_path / "first.txt"
    chapter.write_text("ABC 猫", encoding="utf-8")
    create_draft(
        DraftCreate(
            operation="draft.create",
            output=str(source),
            metadata=DraftMetadata(
                title="Book",
                language="en",
                extra=[CreateMetadata(field="description", value="Description")],
            ),
        )
    )
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[
                DraftChapterPut(
                    operation="draft.chapter_put",
                    id="first",
                    chapter=CreateChapter(
                        source=str(chapter),
                        sha256=path_digest(chapter),
                        filename="first.xhtml",
                        title="First",
                        format="txt",
                    ),
                ),
                DraftAssetPut(
                    operation="draft.asset_put",
                    asset=CreateFont(
                        source=str(font),
                        sha256=path_digest(font),
                        filename="test.ttf",
                        license_confirmed=True,
                    ),
                ),
            ],
        )
    )
    original = font.read_bytes()
    font.unlink()
    request = DraftQuery(
        operation="draft.query", source=str(source), kind="fonts", characters="猫"
    )
    result = query_draft(request)
    assert "EPUBKit Test" in str(result["fonts"])
    assert (
        query_draft(request.model_copy(update={"resource": "EPUB/fonts/test.ttf"}))
        == result
    )
    assert (
        query_draft(request.model_copy(update={"resource": "EPUB/fonts/missing.ttf"}))[
            "fonts"
        ]
        == []
    )
    output = tmp_path / "book.epub"
    assert publish_draft(
        DraftPublish(
            operation="draft.publish",
            source=str(source),
            expected_revision=1,
            output=str(output),
        )
    ).validated
    with ZipFile(output) as archive:
        assert archive.read("EPUB/fonts/test.ttf") == original
        assert b"<dc:description>Description</dc:description>" in archive.read(
            "EPUB/book.opf"
        )


@pytest.mark.parametrize("kind", ["fonts"])
@pytest.mark.parametrize("offset", [0, 100])
def test_font_compact_query_parity(book: Path, kind: str, offset: int) -> None:
    options = QueryOptions.model_validate(
        {"kind": kind, "resource": FONT, "offset": offset, "include_digest": True}
    )
    request = QueryRequest(source=str(book), **options.model_dump())
    result = query_book(request)
    expected = result.model_dump()
    compact = result.compact_dump()
    assert kind in compact
    assert compact[kind] == expected[kind]
    assert bool(compact[kind]) == (offset == 0)
    assert compact["next_offset"] is None
    batch = BatchQuery(
        operation="query.batch",
        source=str(book),
        source_sha256=path_digest(book),
        queries=[options],
    )
    output = query_batch(batch, compact=True)
    assert output["results"] == [compact]


def test_all_native_query_serialization_paths(book: Path) -> None:
    css = "OPS/style.css"
    requests = [
        ({"kind": "content", "resource": CHAPTER, "text": "猫"}, "matches"),
        ({"kind": "spine"}, "spine"),
        ({"kind": "navigation"}, "navigation"),
        ({"kind": "resources"}, "resources"),
        ({"kind": "references", "resource": FONT}, "references"),
        ({"kind": "style_inventory", "resource": css}, "style_inventory"),
        (
            {"kind": "selector", "resource": CHAPTER, "selector": "p"},
            "selector_matches",
        ),
        ({"kind": "fonts"}, "fonts"),
        ({"kind": "unused"}, "resources"),
        ({"kind": "nodes", "resource": CHAPTER}, "nodes"),
        ({"kind": "rules", "resource": css}, "rules"),
        ({"kind": "bytes", "resource": FONT}, "bytes"),
        ({"kind": "metadata"}, "nodes"),
        ({"kind": "package", "path": []}, "nodes"),
        ({"kind": "content"}, "documents"),
    ]
    before = path_digest(book)
    options = [
        QueryOptions.model_validate({**payload, "include_digest": True})
        for payload, _ in requests
    ]
    batch = BatchQuery(
        operation="query.batch",
        source=str(book),
        source_sha256=before,
        queries=options,
    )
    full = query_batch(batch)
    compact = query_batch(batch, compact=True)
    full_rows, compact_rows = full["results"], compact["results"]
    assert isinstance(full_rows, list) and isinstance(compact_rows, list)
    for option, (_, field), full_row, compact_row in zip(
        options, requests, full_rows, compact_rows, strict=True
    ):
        result = query_book(QueryRequest(source=str(book), **option.model_dump()))
        assert full_row == result.model_dump()
        assert compact_row == result.compact_dump()
        assert field in compact_row
        assert compact_row[field] == full_row[field]
        assert compact_row["issues"] == full_row["issues"]
        assert compact_row["next_offset"] == full_row["next_offset"]
    assert path_digest(book) == before
