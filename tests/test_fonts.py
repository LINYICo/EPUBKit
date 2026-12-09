from hashlib import sha1, sha256
from io import BytesIO
from pathlib import Path
from shutil import which
from zipfile import ZIP_STORED, ZipFile

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.otlLib.builder import buildStatTable
from fontTools.pens.recordingPen import RecordingPen
from fontTools.pens.t2CharStringPen import T2CharStringPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.TupleVariation import TupleVariation

from epubkit.book.archive import path_digest, write_candidate
from epubkit.engine import query_book
from epubkit.models import (
    AssetEdit,
    EditRequest,
    EPUBError,
    FontConvert,
    FontDeobfuscate,
    FontEmbed,
    FontInstantiate,
    FontReplace,
    FontSubset,
    QueryRequest,
)
from epubkit.tools.fonts import convert_font, inspect_font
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


def plan(book: Path, output: Path, extra: str = "一") -> EditRequest:
    row = query_book(QueryRequest(source=str(book), kind="fonts", resource=FONT)).fonts[
        0
    ]
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=[
            FontSubset(
                operation="font.subset",
                resource=FONT,
                expected_sha256=row.sha256,
                retain_text=extra,
                license_confirmed=True,
            )
        ],
    )


def test_font_query(book: Path) -> None:
    result = query_book(
        QueryRequest(source=str(book), kind="fonts", characters="A猫🙂")
    )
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
    result = query_book(
        QueryRequest(source=str(output), kind="fonts", characters="ABC猫é一丁")
    )
    row = result.fonts[0]
    assert row.missing_characters == ["丁"]
    with ZipFile(output) as archive:
        assert archive.read(CHAPTER) == XHTML.encode()
        assert archive.read("OPS/style.css") == CSS.encode()


def test_subset(book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.transaction.validate", lambda path: (True, {"messages": []})
    )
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
    request.operations[0] = request.operations[0].model_copy(
        update={"expected_sha256": "0" * 64}
    )
    with pytest.raises(EPUBError, match="Font digest"):
        execute(request)
    assert not output.exists()


def test_dynamic_content_blocks_subset(tmp_path: Path) -> None:
    book = make_book(
        tmp_path / "source.epub",
        chapter=XHTML.replace("</body>", "<script>1</script></body>"),
    )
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
        "epubkit.transaction.validate", lambda path: (True, {"messages": []})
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


def test_embed(book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.transaction.validate", lambda path: (True, {"messages": []})
    )
    assert_embed(book, tmp_path)


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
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


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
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


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_convert_embedded_font(book: Path, tmp_path: Path) -> None:
    row = query_book(QueryRequest(source=str(book), kind="fonts", resource=FONT)).fonts[
        0
    ]
    destination = "OPS/fonts/converted.woff2"
    output = tmp_path / "converted.epub"
    result = execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=path_digest(book),
            operations=[
                FontConvert(
                    operation="font.convert",
                    resource=FONT,
                    expected_sha256=row.sha256,
                    destination=destination,
                    id="converted",
                    format="woff2",
                    license_confirmed=True,
                )
            ],
        )
    )
    assert result.validated
    with ZipFile(book) as original, ZipFile(output) as archive:
        assert archive.read(FONT) == original.read(FONT)
        assert archive.read(destination).startswith(b"wOF2")
    converted = query_book(
        QueryRequest(source=str(output), kind="fonts", resource=destination)
    ).fonts[0]
    assert converted.format == "woff2" and converted.family == row.family


def test_font_usage_direct_text(book: Path) -> None:
    result = query_book(
        QueryRequest(source=str(book), kind="font_usage", resource=CHAPTER, path=[2, 2])
    )
    assert result.cascade is not None and result.cascade.resolved_value == "Test"
    assert result.font_usage is not None
    assert result.font_usage.families == ["Test"]
    assert result.font_usage.sample_source == "direct_text"
    assert result.font_usage.character_count == 5
    assert result.font_usage.matching_faces == 1
    assert result.font_usage.status == "candidate"
    assert result.font_faces[0].font_resources == [FONT]
    assert result.fonts[0].missing_characters == []
    assert result.fonts[0].covered_characters == 5


def test_font_usage_explicit_sample(book: Path) -> None:
    result = query_book(
        QueryRequest(
            source=str(book),
            kind="font_usage",
            resource=CHAPTER,
            path=[2, 2],
            characters="A猫🙂",
        )
    )
    assert result.font_usage is not None
    assert result.font_usage.sample_source == "provided"
    assert result.font_usage.character_count == 3
    assert result.fonts[0].missing_characters == ["🙂"]


def test_font_usage_fallback_and_range(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "font-range.epub"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                "OPS/style.css": (
                    b'@font-face { font-family: Test; src: local("Test"), '
                    b'url("fonts/test.ttf"); unicode-range: U+0041-005A; } '
                    b"p { font-family: Test, serif; }"
                )
            },
        )
    result = query_book(
        QueryRequest(
            source=str(source), kind="font_usage", resource=CHAPTER, path=[2, 2]
        )
    )
    assert result.font_usage is not None and result.font_usage.status == "partial"
    assert result.font_usage.families == ["Test", "serif"]
    assert result.font_faces[0].unicode_ranges == [(65, 90)]
    assert result.font_faces[0].eligible_characters == 3
    assert result.font_faces[0].excluded_characters == ["é", "猫"]
    assert result.font_faces[0].coverage[0].covered_characters == 3
    assert result.font_faces[0].coverage[0].missing_characters == []
    assert result.font_faces[0].issues
    assert result.fonts[0].covered_characters == 5


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("U+0041-005A, U+0061, U+4??", [(65, 90), (97, 97), (1024, 1279)]),
        ("U+41-5A, U+50-61", [(65, 97)]),
        ("U+110000", None),
        ("U+5A-41", None),
        ("U+41,", None),
    ],
)
def test_unicode_range_parser(
    value: str, expected: list[tuple[int, int]] | None
) -> None:
    from epubkit.tools.font_usage import unicode_ranges

    assert unicode_ranges(value) == expected


@pytest.mark.parametrize("referenced", [False, True])
def test_font_references(book: Path, tmp_path: Path, referenced: bool) -> None:
    source = tmp_path / "font-references.epub"
    with ZipFile(book) as archive:
        write_candidate(
            archive, source, {"OPS/style.css": CSS.encode() if referenced else b""}
        )
    result = query_book(
        QueryRequest(source=str(source), kind="font_references", resource=FONT)
    )
    assert not result.issues
    row = result.font_references[0]
    assert row.reference_count == int(referenced)
    assert row.status == ("referenced" if referenced else "unreferenced")
    assert row.removable_candidate is not referenced


def test_font_references_partial(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "font-unknown.epub"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {"OPS/style.css": b"p { background: var(--unknown); }"},
        )
    result = query_book(
        QueryRequest(source=str(source), kind="font_references", resource=FONT)
    )
    assert result.issues
    assert result.font_references[0].status == "partial"
    assert not result.font_references[0].removable_candidate


@pytest.mark.parametrize("embedded", [False, True])
@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_convert_and_migrate_font_sources(
    book: Path, tmp_path: Path, embedded: bool
) -> None:
    source = tmp_path / "font-migration.epub"
    css = (
        '@font-face { font-family: Test; src: url("fonts/test.ttf") '
        'format("truetype"); } p { font-family: Test; }'
    )
    with ZipFile(book) as archive:
        changes = {"OPS/style.css": css.encode()}
        if embedded:
            changes["OPS/style.css"] = b""
            changes[CHAPTER] = archive.read(CHAPTER).replace(
                b"</head>", ("<style>" + css + "</style></head>").encode()
            )
        write_candidate(archive, source, changes)
    original = path_digest(source)
    row = query_book(
        QueryRequest(source=str(source), kind="font_references", resource=FONT)
    ).font_references[0]
    destination = "OPS/web/converted.woff2"
    output = tmp_path / "migrated.epub"
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                FontConvert(
                    operation="font.convert",
                    resource=FONT,
                    expected_sha256=row.sha256,
                    destination=destination,
                    id="converted",
                    format="woff2",
                    license_confirmed=True,
                    migrate_references=True,
                    expected_references=row.reference_count,
                )
            ],
        )
    )
    assert result.validated and result.changes[0].reference_count == 1
    assert path_digest(source) == original
    with ZipFile(source) as before, ZipFile(output) as archive:
        assert before.read(FONT) == archive.read(FONT)
        assert archive.read(destination).startswith(b"wOF2")
        data = archive.read(CHAPTER if embedded else "OPS/style.css")
        assert b'url("web/converted.woff2")' in data
        assert b'format("woff2")' in data
        assert b"fonts/test.ttf" not in data
    old = query_book(
        QueryRequest(source=str(output), kind="font_references", resource=FONT)
    ).font_references[0]
    assert old.removable_candidate


@pytest.mark.parametrize("stale", [False, True])
def test_font_migration_rejects_incomplete_sources(
    book: Path, tmp_path: Path, stale: bool
) -> None:
    source = tmp_path / "font-migration-rejected.epub"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                "OPS/style.css": CSS.encode()
                + (b"" if stale else b"p { background: url(fonts/test.ttf); }")
            },
        )
    original = path_digest(source)
    row = query_book(
        QueryRequest(source=str(source), kind="font_references", resource=FONT)
    ).font_references[0]
    output = tmp_path / "rejected.epub"
    with pytest.raises(EPUBError, match="count differs" if stale else "editable font"):
        execute(
            EditRequest(
                source=str(source),
                output=str(output),
                source_sha256=original,
                operations=[
                    FontConvert(
                        operation="font.convert",
                        resource=FONT,
                        expected_sha256=row.sha256,
                        destination="OPS/web/converted.woff2",
                        id="converted",
                        format="woff2",
                        license_confirmed=True,
                        migrate_references=True,
                        expected_references=0 if stale else row.reference_count,
                    )
                ],
            )
        )
    assert not output.exists() and path_digest(source) == original


@pytest.mark.parametrize(
    ("weight", "style", "width", "expected"),
    [
        ("700", "italic", "condensed", "match"),
        ("400", "italic", "condensed", "mismatch"),
        ("700", "normal", "condensed", "mismatch"),
        ("700", "italic", "expanded", "mismatch"),
        ("bolder", "italic", "condensed", "unknown"),
    ],
)
def test_font_descriptor_matching(
    book: Path, tmp_path: Path, weight: str, style: str, width: str, expected: str
) -> None:
    source = tmp_path / "descriptor.epub"
    sheet = (
        '@font-face { font-family: Test; src: url("fonts/test.ttf"); '
        "font-weight: 600 800; font-style: italic; font-stretch: 75%; } "
        f"p {{ font-family: Test; font-weight: {weight}; font-style: {style}; "
        f"font-width: {width}; }}"
    )
    with ZipFile(book) as archive:
        write_candidate(archive, source, {"OPS/style.css": sheet.encode()})
    result = query_book(
        QueryRequest(
            source=str(source), kind="font_usage", resource=CHAPTER, path=[2, 2]
        )
    )
    assert result.font_usage is not None
    face = result.font_faces[0]
    assert face.descriptor_match is not None
    assert face.descriptor_match.status == expected
    assert result.font_usage.descriptor_matching_faces == int(expected == "match")
    assert result.font_usage.combined_covered_characters == (
        5 if expected == "match" else 0
    )


def test_font_combined_coverage_and_pagination(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "font-union.epub"
    sheet = (
        '@font-face { font-family: Latin; src: url("fonts/test.ttf"); '
        "unicode-range: U+0-FF; } "
        '@font-face { font-family: CJK; src: url("fonts/test.ttf"); '
        "unicode-range: U+4E00-9FFF; } "
        "p { font-family: Latin, CJK; }"
    )
    with ZipFile(book) as archive:
        write_candidate(archive, source, {"OPS/style.css": sheet.encode()})
    request = QueryRequest(
        source=str(source), kind="font_usage", resource=CHAPTER, path=[2, 2]
    )
    result = query_book(request)
    assert result.font_usage is not None
    assert result.font_usage.coverage_scope == "all_faces"
    assert result.font_usage.combined_covered_characters == 5
    assert result.font_usage.combined_missing_characters == []
    assert [row.covered_characters for row in result.font_usage.family_coverage] == [
        4,
        1,
    ]
    result = query_book(request.model_copy(update={"limit": 1}))
    assert result.font_usage is not None
    assert result.font_usage.coverage_scope == "page"
    assert result.font_usage.combined_missing_characters == ["猫"]
    assert result.next_offset == 1


def test_font_width_alias_and_shorthand_reset(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "font-width.epub"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                "OPS/style.css": (
                    CSS + " p { font-stretch: condensed; font: 1em Test; }"
                ).encode()
            },
        )
    result = query_book(
        QueryRequest(
            source=str(source),
            kind="style_cascade",
            resource=CHAPTER,
            path=[2, 2],
            style_property="font-stretch",
        )
    )
    assert result.cascade is not None
    assert result.cascade.property == "font-width"
    assert result.cascade.resolved_value == "normal"


def test_font_internal_style_metadata() -> None:
    row = inspect_font(FONT, "font/ttf", synthetic_font(), None)
    assert row.weight == 400
    assert row.width_class == 5
    assert row.italic is False


@pytest.mark.parametrize(
    ("style", "expected"), [("oblique 12deg", "match"), ("oblique 30deg", "mismatch")]
)
def test_font_oblique_descriptor(style: str, expected: str) -> None:
    from epubkit.tools.font_matching import descriptor_match

    match = descriptor_match({"font-style": "oblique 10deg 20deg"}, 400, style, 100)
    assert match.style == expected
    assert match.status == expected


@pytest.mark.parametrize("embedded", [False, True])
@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_subset_range_synchronization(
    book: Path, tmp_path: Path, embedded: bool
) -> None:
    source = tmp_path / "subset-range.epub"
    sheet = (
        '@font-face { font-family: Test; src: url("fonts/test.ttf"); '
        "unicode-range: U+0-FF, U+4E00-9FFF; } p { font-family: Test; }"
    )
    with ZipFile(book) as archive:
        changes = {"OPS/style.css": sheet.encode()}
        if embedded:
            changes["OPS/style.css"] = b""
            changes[CHAPTER] = archive.read(CHAPTER).replace(
                b"</head>", ("<style>" + sheet + "</style></head>").encode()
            )
        write_candidate(archive, source, changes)
    original = path_digest(source)
    output = tmp_path / "subset-range-output.epub"
    request = plan(source, output)
    request.operations[0] = request.operations[0].model_copy(
        update={"synchronize_unicode_range": True, "expected_references": 1}
    )
    result = execute(request)
    assert result.validated and result.changes[0].reference_count == 1
    assert path_digest(source) == original
    usage = query_book(
        QueryRequest(
            source=str(output),
            kind="font_usage",
            resource=CHAPTER,
            path=[2, 2],
            characters="A猫é一丁\u0301",
        )
    )
    face = usage.font_faces[0]
    assert face.unicode_ranges is not None
    assert face.excluded_characters == ["\u0301", "丁"]
    assert face.coverage[0].covered_characters == 4
    assert usage.font_usage is not None
    assert usage.font_usage.combined_covered_characters == 4
    with ZipFile(output) as archive, ZipFile(source) as initial:
        assert len(archive.read(FONT)) < len(initial.read(FONT))
        with TTFont(BytesIO(archive.read(FONT))) as font:
            mapped = set().union(*(table.cmap for table in font["cmap"].tables))
            declared = {
                point
                for start, end in face.unicode_ranges
                for point in range(start, end + 1)
            }
            assert declared == {
                point for point in mapped if point <= 255 or 0x4E00 <= point <= 0x9FFF
            }


@pytest.mark.parametrize(
    ("sheet", "expected_count", "message"),
    [
        (CSS, 0, "count differs"),
        (
            '@font-face { font-family: Test; src: local("Test"), url(fonts/test.ttf); }',
            1,
            "one local font source",
        ),
        (
            (
                "@font-face { font-family: Test; src: url(fonts/test.ttf); "
                "unicode-range: U+4E01; }"
            ),
            1,
            "empty font face range",
        ),
    ],
)
def test_subset_range_synchronization_rejects(
    book: Path, tmp_path: Path, sheet: str, expected_count: int, message: str
) -> None:
    source = tmp_path / "subset-range-rejected.epub"
    with ZipFile(book) as archive:
        write_candidate(archive, source, {"OPS/style.css": sheet.encode()})
    original = path_digest(source)
    output = tmp_path / "rejected.epub"
    request = plan(source, output)
    request.operations[0] = request.operations[0].model_copy(
        update={
            "synchronize_unicode_range": True,
            "expected_references": expected_count,
        }
    )
    with pytest.raises(EPUBError, match=message):
        execute(request)
    assert not output.exists() and path_digest(source) == original


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_mixed_text_font_optimization_pipeline(book: Path, tmp_path: Path) -> None:
    original = path_digest(book)
    subset_output = tmp_path / "subset-pipeline.epub"
    request = plan(book, subset_output)
    request.operations[0] = request.operations[0].model_copy(
        update={"synchronize_unicode_range": True, "expected_references": 1}
    )
    subset_result = execute(request)
    assert subset_result.validated
    subset_digest = path_digest(subset_output)
    source = query_book(
        QueryRequest(source=str(subset_output), kind="font_references", resource=FONT)
    ).font_references[0]
    destination = "OPS/fonts/optimized.woff2"
    output = tmp_path / "optimized.epub"
    result = execute(
        EditRequest(
            source=str(subset_output),
            output=str(output),
            source_sha256=subset_digest,
            operations=[
                FontConvert(
                    operation="font.convert",
                    resource=FONT,
                    expected_sha256=source.sha256,
                    destination=destination,
                    id="optimized",
                    format="woff2",
                    license_confirmed=True,
                    migrate_references=True,
                    expected_references=source.reference_count,
                ),
                AssetEdit(
                    operation="resource.remove",
                    resource=FONT,
                    expected_sha256=source.sha256,
                ),
            ],
        )
    )
    assert result.validated
    assert {"font.convert", "resource.remove"}.issubset(
        {change.field for change in result.changes}
    )
    assert path_digest(book) == original
    assert path_digest(subset_output) == subset_digest
    with ZipFile(output) as archive, ZipFile(book) as initial:
        assert FONT not in archive.namelist()
        assert archive.read(destination).startswith(b"wOF2")
        assert archive.read(CHAPTER) == initial.read(CHAPTER)
        assert archive.read("OPS/nav.xhtml") == initial.read("OPS/nav.xhtml")
        assert b"fonts/optimized.woff2" in archive.read("OPS/style.css")
        assert b"unicode-range:" in archive.read("OPS/style.css")
        assert b"fonts/test.ttf" not in archive.read("OPS/style.css")
        assert len(archive.read(destination)) < len(initial.read(FONT))
    usage = query_book(
        QueryRequest(
            source=str(output),
            kind="font_usage",
            resource=CHAPTER,
            path=[2, 2],
            characters="ABC猫é一丁",
        )
    )
    assert usage.font_usage is not None
    assert usage.font_usage.coverage_scope == "all_faces"
    assert usage.font_usage.combined_covered_characters == 6
    assert usage.font_usage.combined_missing_characters == ["丁"]
    assert usage.font_faces[0].font_resources == [destination]
    refs = query_book(QueryRequest(source=str(output), kind="font_references"))
    assert [row.resource for row in refs.font_references] == [destination]
    assert refs.font_references[0].reference_count == 1


@pytest.mark.parametrize(
    ("weight", "width", "style", "expected"),
    [
        (450, 100, "normal", [2, 1, 3]),
        (400, 100, "normal", [2, 1, 3]),
        (550, 100, "normal", [3, 2, 1]),
        (350, 100, "normal", [1, 2, 3]),
    ],
)
def test_nearest_weight_priority(
    weight: int, width: int, style: str, expected: list[int]
) -> None:
    from epubkit.tools.font_matching import nearest_priority

    ranks = [
        nearest_priority({"font-weight": str(value)}, weight, style, width)
        for value in (300, 500, 700)
    ]
    assert all(rank is not None for rank in ranks)
    order = sorted(rank for rank in ranks if rank is not None)
    assert [order.index(rank) + 1 for rank in ranks if rank is not None] == expected


def test_nearest_width_and_style_precedence() -> None:
    from epubkit.tools.font_matching import nearest_priority

    narrow = nearest_priority(
        {"font-width": "75%", "font-style": "normal", "font-weight": "300"},
        700,
        "italic",
        100,
    )
    wide = nearest_priority(
        {"font-width": "110%", "font-style": "italic", "font-weight": "700"},
        700,
        "italic",
        100,
    )
    assert narrow is not None and wide is not None and narrow < wide
    italic = nearest_priority({"font-style": "italic"}, 700, "italic", 100)
    normal = nearest_priority({"font-weight": "700"}, 700, "italic", 100)
    assert italic is not None and normal is not None and italic < normal


def test_nearest_interval_priority() -> None:
    from epubkit.tools.font_matching import nearest_priority

    exact = nearest_priority(
        {"font-weight": "350 650", "font-width": "75% 125%"}, 450, "normal", 100
    )
    other = nearest_priority({"font-weight": "500"}, 450, "normal", 100)
    assert exact is not None and other is not None and exact < other
    assert nearest_priority({"font-style": "oblique"}, 400, "italic", 100) is None


def test_ordered_font_fallback_candidates(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "fallback.epub"
    sheet = (
        '@font-face { font-family: Latin; src: url("fonts/test.ttf"); '
        "font-weight: 500; unicode-range: U+0-FF; } "
        '@font-face { font-family: Latin; src: url("fonts/test.ttf"); '
        "font-weight: 300; } "
        '@font-face { font-family: CJK; src: url("fonts/test.ttf"); '
        "font-weight: 500; unicode-range: U+4E00-9FFF; } "
        "p { font-family: Latin, CJK; font-weight: 450; }"
    )
    with ZipFile(book) as archive:
        write_candidate(archive, source, {"OPS/style.css": sheet.encode()})
    request = QueryRequest(
        source=str(source), kind="font_usage", resource=CHAPTER, path=[2, 2]
    )
    result = query_book(request)
    assert [face.nearest_rank for face in result.font_faces] == [1, 2, 1]
    assert result.font_usage is not None
    assert result.font_usage.combined_covered_characters == 0
    assert result.font_usage.fallback_status == "candidate"
    rows = result.font_usage.fallback_candidates
    assert [row.family for row in rows] == ["Latin", "CJK"]
    assert rows[0].newly_covered == ["A", "B", "C", "é"]
    assert rows[1].newly_covered == ["猫"]
    assert result.font_usage.fallback_missing_characters == []
    page = query_book(request.model_copy(update={"limit": 1}))
    assert page.font_faces[0].nearest_rank == 1
    assert page.font_usage is not None
    assert page.font_usage.fallback_status == "unavailable"
    assert page.font_usage.fallback_candidates == []


def test_fallback_unknown_face_and_system_family(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "fallback-unknown.epub"
    sheet = (
        '@font-face { font-family: Test; src: url("fonts/test.ttf"); } '
        '@font-face { font-family: Test; src: url("fonts/test.ttf"); '
        "font-style: oblique; } p { font-family: serif, Test; }"
    )
    with ZipFile(book) as archive:
        write_candidate(archive, source, {"OPS/style.css": sheet.encode()})
    result = query_book(
        QueryRequest(
            source=str(source), kind="font_usage", resource=CHAPTER, path=[2, 2]
        )
    )
    assert result.font_usage is not None
    assert result.font_usage.fallback_status == "partial"
    assert all(face.nearest_rank is None for face in result.font_faces)
    assert [row.status for row in result.font_usage.fallback_candidates] == [
        "unresolved",
        "unresolved",
    ]


def test_composite_font_source_order(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "composite.epub"
    later = "OPS/fonts/later.ttf"
    sheet = (
        '@font-face { font-family: Test; src: url("fonts/test.ttf"); '
        "unicode-range: U+0-FF; } "
        '@font-face { font-family: Test; src: url("fonts/later.ttf"); '
        "unicode-range: U+41-43, U+4E00-9FFF; } p { font-family: Test; }"
    )
    with ZipFile(book) as archive:
        opf = archive.read("OPS/book.opf").replace(
            b"</manifest>",
            b'<item id="later" href="fonts/later.ttf" media-type="font/ttf"/></manifest>',
        )
        write_candidate(
            archive,
            source,
            {"OPS/book.opf": opf, "OPS/style.css": sheet.encode()},
            additions={later: archive.read(FONT)},
        )
    result = query_book(
        QueryRequest(
            source=str(source), kind="font_usage", resource=CHAPTER, path=[2, 2]
        )
    )
    assert result.font_usage is not None
    row = result.font_usage.fallback_candidates[0]
    assert row.source_order == "composite"
    assert row.status == "candidate"
    assert row.newly_covered == ["A", "B", "C", "é", "猫"]
    assert [item.resource for item in row.sources] == [later, FONT]
    assert row.sources[0].characters == ["A", "B", "C", "猫"]
    assert row.sources[1].characters == ["é"]
    assert row.sources[0].rule_path == result.font_faces[1].rule_path


def test_ambiguous_nearest_face_tie(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "ambiguous-font.epub"
    sheet = (
        '@font-face { font-family: Test; src: url("fonts/test.ttf"); '
        "font-weight: 400 600; } "
        '@font-face { font-family: Test; src: url("fonts/test.ttf"); '
        "font-weight: 450 550; } p { font-family: Test; font-weight: 500; }"
    )
    with ZipFile(book) as archive:
        write_candidate(archive, source, {"OPS/style.css": sheet.encode()})
    result = query_book(
        QueryRequest(
            source=str(source), kind="font_usage", resource=CHAPTER, path=[2, 2]
        )
    )
    assert result.font_usage is not None
    assert result.font_usage.fallback_status == "partial"
    assert [face.nearest_rank for face in result.font_faces] == [1, 1]
    row = result.font_usage.fallback_candidates[0]
    assert row.source_order == "ambiguous"
    assert row.sources == []
    assert row.covered_characters == 5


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


@pytest.mark.parametrize("flavor", [None, "woff2"])
@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_cff_subset(book: Path, tmp_path: Path, flavor: str | None) -> None:
    suffix = flavor or "otf"
    resource = "OPS/fonts/cff." + suffix
    source = tmp_path / "cff.epub"
    stream = BytesIO()
    with TTFont(BytesIO(synthetic_cff())) as font:
        font.flavor = flavor
        font.save(stream)
    data = stream.getvalue()
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                "OPS/book.opf": archive.read("OPS/book.opf").replace(
                    b'fonts/test.ttf" media-type="font/ttf',
                    f'fonts/cff.{suffix}" media-type="font/{suffix}'.encode(),
                ),
                "OPS/style.css": CSS.replace(
                    "fonts/test.ttf", f"fonts/cff.{suffix}"
                ).encode(),
            },
            additions={resource: data},
            deletions={FONT},
        )
    original = path_digest(source)
    info = query_book(
        QueryRequest(source=str(source), kind="fonts", resource=resource)
    ).fonts[0]
    assert info.outline == "cff" and info.subset_supported
    output = tmp_path / "cff-subset.epub"
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                FontSubset(
                    operation="font.subset",
                    resource=resource,
                    expected_sha256=info.sha256,
                    retain_text="一",
                    license_confirmed=True,
                    synchronize_unicode_range=True,
                    expected_references=1,
                )
            ],
        )
    )
    assert result.validated
    assert path_digest(source) == original
    with ZipFile(output) as archive:
        final = archive.read(resource)
        assert len(final) < len(data)
        assert archive.read(CHAPTER) == XHTML.encode()
        assert b"unicode-range:" in archive.read("OPS/style.css")
    with TTFont(BytesIO(data)) as old, TTFont(BytesIO(final)) as new:
        assert new.flavor == flavor
        assert "CFF " in new and "glyf" not in new
        old_cmap, new_cmap = old.getBestCmap(), new.getBestCmap()
        assert old_cmap is not None and new_cmap is not None
        assert ord("丁") not in new_cmap
        for char in "ABC猫é一":
            point = ord(char)
            assert old_cmap[point] == new_cmap[point]
            name = new_cmap[point]
            before, after = RecordingPen(), RecordingPen()
            old.getGlyphSet()[name].draw(before)
            new.getGlyphSet()[name].draw(after)
            assert before.value == after.value
            assert old["hmtx"].metrics[name] == new["hmtx"].metrics[name]


def test_cff_restricted_subset() -> None:
    row = inspect_font("test.otf", "font/otf", synthetic_cff(256), None)
    assert row.outline == "cff"
    assert not row.subset_supported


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
    assert row.subset_supported and row.instantiate_supported
    assert row.covered_characters == 2
    assert [
        (axis.tag, axis.minimum, axis.default, axis.maximum) for axis in row.axes
    ] == [("wght", 100, 400, 900), ("wdth", 75, 100, 125)]
    assert row.axes[0].name == "Weight"
    assert row.instances[0].name == "Bold"
    assert row.instances[0].coordinates == {"wght": 700, "wdth": 100}
    assert row.instances[0].postscript_name == "EPUBKitTest-Bold"


def variable_book(book: Path, tmp_path: Path) -> Path:
    source = tmp_path / "variable.epub"
    with ZipFile(book) as archive:
        write_candidate(archive, source, {FONT: synthetic_variable()})
    return source


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_variable_subset(book: Path, tmp_path: Path) -> None:
    source = variable_book(book, tmp_path)
    original = path_digest(source)
    output = tmp_path / "variable-subset.epub"
    assert execute(plan(source, output)).validated
    assert path_digest(source) == original
    before = query_book(
        QueryRequest(source=str(source), kind="fonts", resource=FONT)
    ).fonts[0]
    after = query_book(
        QueryRequest(source=str(output), kind="fonts", resource=FONT, characters="A猫丁")
    ).fonts[0]
    assert after.variable and after.axes == before.axes
    assert after.instances == before.instances
    assert after.missing_characters == ["丁"]
    assert after.size < before.size
    with ZipFile(source) as initial, ZipFile(output) as final:
        with (
            TTFont(BytesIO(initial.read(FONT))) as old,
            TTFont(BytesIO(final.read(FONT))) as new,
        ):
            for weight in (100, 400, 700, 900):
                old_pen, new_pen = RecordingPen(), RecordingPen()
                old_name = (old.getBestCmap() or {})[ord("A")]
                new_name = (new.getBestCmap() or {})[ord("A")]
                old.getGlyphSet(location={"wght": weight})[old_name].draw(old_pen)
                new.getGlyphSet(location={"wght": weight})[new_name].draw(new_pen)
                assert old_pen.value == new_pen.value


def instance_plan(
    source: Path, output: Path, coordinates: dict[str, float]
) -> EditRequest:
    info = query_book(
        QueryRequest(source=str(source), kind="fonts", resource=FONT)
    ).fonts[0]
    return EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source),
        operations=[
            FontInstantiate(
                operation="font.instantiate",
                resource=FONT,
                expected_sha256=info.sha256,
                destination="OPS/fonts/bold.ttf",
                id="bold",
                coordinates=coordinates,
                license_confirmed=True,
            )
        ],
    )


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_font_instantiate(book: Path, tmp_path: Path) -> None:
    source = variable_book(book, tmp_path)
    original = path_digest(source)
    output = tmp_path / "instance.epub"
    assert execute(instance_plan(source, output, {"wght": 700, "wdth": 100})).validated
    assert path_digest(source) == original
    destination = "OPS/fonts/bold.ttf"
    row = query_book(
        QueryRequest(source=str(output), kind="fonts", resource=destination)
    ).fonts[0]
    assert not row.variable and row.weight == 700
    assert row.axes == [] and row.instances == []
    with ZipFile(source) as initial, ZipFile(output) as final:
        assert final.read(FONT) == initial.read(FONT)
        assert final.read("OPS/style.css") == initial.read("OPS/style.css")
        with (
            TTFont(BytesIO(initial.read(FONT))) as old,
            TTFont(BytesIO(final.read(destination))) as new,
        ):
            old_pen, new_pen = RecordingPen(), RecordingPen()
            old_name = (old.getBestCmap() or {})[ord("A")]
            new_name = (new.getBestCmap() or {})[ord("A")]
            old.getGlyphSet(location={"wght": 700, "wdth": 100})[old_name].draw(old_pen)
            new.getGlyphSet()[new_name].draw(new_pen)
            assert old_pen.value == new_pen.value


@pytest.mark.parametrize(
    ("coordinates", "message"),
    [
        ({"wght": 700}, "every variation axis"),
        ({"wght": 1000, "wdth": 100}, "outside axis bounds"),
        ({"wght": 700, "fake": 100}, "every variation axis"),
    ],
)
def test_invalid_instance_coordinates(
    book: Path, tmp_path: Path, coordinates: dict[str, float], message: str
) -> None:
    source = variable_book(book, tmp_path)
    original = path_digest(source)
    output = tmp_path / "rejected-instance.epub"
    with pytest.raises(EPUBError, match=message):
        execute(instance_plan(source, output, coordinates))
    assert not output.exists() and path_digest(source) == original
