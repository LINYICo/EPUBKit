from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest
from PIL import Image

from epubkit.book.archive import has_member, member_digest, path_digest, write_candidate
from epubkit.book.package import Package, package_id_references
from epubkit.book.paths import relative_href
from epubkit.engine import query_batch, query_book
from epubkit.models import (
    AnchorRename,
    EditRequest,
    EPUBError,
    ImageTransform,
    QueryRequest,
    ResourceRename,
)
from epubkit.models.query import BatchQuery, QueryOptions
from epubkit.tools.resources.images import verify_lossless_pixels
from epubkit.tools.resources.references import ReferenceScan, check_references
from epubkit.transaction import execute
from epubkit.validation import validate

IMAGE = "OPS/Images/old.png"
DESTINATION = "OPS/Art/new cover.png"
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
    '<item id="chapter" href="Text/chapter.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="image" href="Images/old.png" media-type="image/png" properties="cover-image"/>'
    '<item id="css" href="Styles/main.css" media-type="text/css"/>'
    '</manifest><spine><itemref idref="chapter"/></spine></package>'
)
NAV = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
    'xml:lang="en" lang="en"><head><title>Contents</title></head><body>'
    '<nav epub:type="toc"><h1>Contents</h1><ol><li><a href="Text/chapter.xhtml">Chapter</a></li>'
    "</ol></nav></body></html>"
)
CHAPTER = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">'
    '<head><title>Chapter</title><link rel="stylesheet" href="../Styles/main.css" type="text/css"/></head>'
    '<body><h1>Chapter</h1><p><img src="../Images/old.png" alt="Cover"/></p>'
    '<p style="background-image: url(../Images/old.png)">Text</p></body></html>'
)
CSS = 'body { background-image: url("../Images/old.png"); }'


@pytest.fixture
def book(tmp_path: Path) -> Path:
    source = tmp_path / "source.epub"
    data = BytesIO()
    with Image.new("RGB", (40, 60), "blue") as image:
        image.save(data, format="PNG")
    with ZipFile(source, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", PACKAGE)
        archive.writestr("OPS/nav.xhtml", NAV)
        archive.writestr("OPS/Text/chapter.xhtml", CHAPTER)
        archive.writestr("OPS/Styles/main.css", CSS)
        archive.writestr(IMAGE, data.getvalue())
    return source


@pytest.mark.parametrize(
    ("fragment", "expected"),
    [
        (None, "../Art/new%20cover.png"),
        ("", "../Art/new%20cover.png#"),
        ("a%20b", "../Art/new%20cover.png#a%20b"),
    ],
)
def test_relative_href_fragment(fragment: str | None, expected: str) -> None:
    assert relative_href("OPS/Text/chapter.xhtml", DESTINATION, fragment) == expected


def test_package_reference_guards(book: Path) -> None:
    with ZipFile(book) as archive:
        package = Package(archive)
        item = package.manifest_items()["chapter"]
        spine_item = package.spine_node()[0]
        assert "chapter" in package_id_references(package, include_ids=True)
        assert "chapter" not in package_id_references(
            package, excluding=(item, spine_item), include_ids=True
        )
        assert has_member(archive, IMAGE, file_only=True)
        assert not has_member(archive, "absent", file_only=True)
        assert not package.resource_path_allowed(package.path)
        assert not package.resource_path_allowed("META-INF/example")
        assert package.resource_path_allowed("OPS/text/chapter.xhtml")


def test_reference_coverage_guard(book: Path) -> None:
    with ZipFile(book) as archive:
        scan = ReferenceScan(Package(archive))
        scan.require_complete("Incomplete")
        with pytest.raises(EPUBError, match="Incomplete") as failure:
            scan.require_complete("Incomplete", complete=False)
        assert failure.value.code == "INCOMPLETE_REFERENCES"
        assert failure.value.details == {"issues": []}

        scan.issue(IMAGE, "Unsupported resource")
        with pytest.raises(EPUBError, match="Incomplete") as failure:
            scan.require_complete("Incomplete", code="INCOMPLETE_COVERAGE")
        assert failure.value.code == "INCOMPLETE_COVERAGE"
        assert failure.value.details == {"issues": [f"{IMAGE}: Unsupported resource"]}


def test_unique_manifest_resource(book: Path) -> None:
    with ZipFile(book) as archive:
        package = Package(archive)
        assert (
            package.require_resource(IMAGE, "Expected image", {"image/png"}).id
            == "image"
        )
        with pytest.raises(EPUBError, match="Expected image") as failure:
            package.require_resource(
                IMAGE, "Expected image", {"text/css"}, code="INVALID_COVER"
            )
        assert failure.value.code == "INVALID_COVER"
        with pytest.raises(EPUBError, match="Missing resource") as failure:
            package.require_resource("missing.png", "Missing resource")
        assert failure.value.code == "INVALID_TARGET"

        original = package.manifest_items()["image"]
        duplicate = deepcopy(original)
        duplicate.set("id", "duplicate")
        duplicate.set("media-type", "text/css")
        original.getparent().append(duplicate)
        with pytest.raises(EPUBError, match="Expected image"):
            package.require_resource(IMAGE, "Expected image", {"image/png"})


def plan(book: Path, output: Path) -> EditRequest:
    inventory = query_book(
        QueryRequest(
            source=str(book),
            kind="resources",
            resource=IMAGE,
            include_digest=True,
        )
    )
    digest = inventory.resources[0].sha256
    assert digest is not None and inventory.source_sha256 is not None
    references = query_book(
        QueryRequest(source=str(book), kind="references", resource=IMAGE)
    )
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=inventory.source_sha256,
        operations=[
            ResourceRename(
                operation="resource.rename",
                resource=IMAGE,
                expected_sha256=digest,
                destination=DESTINATION,
                expected_references=len(references.references),
            )
        ],
    )


def test_reference_query(book: Path) -> None:
    result = query_book(
        QueryRequest(source=str(book), kind="references", resource=IMAGE, limit=2)
    )
    assert not result.issues
    assert len(result.references) == 2 and result.next_offset == 2
    remaining = query_book(
        QueryRequest(
            source=str(book),
            kind="references",
            resource=IMAGE,
            offset=2,
        )
    )
    assert len(remaining.references) == 2 and remaining.next_offset is None
    assert all(
        ref.status == "local" for ref in result.references + remaining.references
    )


def assert_move(book: Path, output: Path) -> None:
    original = path_digest(book)
    result = execute(plan(book, output))
    assert result.validated
    assert result.changes[0].reference_count == 4
    assert path_digest(book) == original
    with ZipFile(book) as before, ZipFile(output) as after:
        assert IMAGE not in after.namelist()
        assert after.read(DESTINATION) == before.read(IMAGE)
        assert after.read("OPS/nav.xhtml") == before.read("OPS/nav.xhtml")
        assert b"Art/new%20cover.png" in after.read("OPS/book.opf")
        assert (
            after.read("OPS/Text/chapter.xhtml").count(b"../Art/new%20cover.png") == 2
        )
        assert b"../Art/new%20cover.png" in after.read("OPS/Styles/main.css")
    refs = query_book(
        QueryRequest(source=str(output), kind="references", resource=DESTINATION)
    )
    assert not refs.issues and len(refs.references) == 4


@pytest.mark.epubcheck
def test_move_with_epubcheck(book: Path, tmp_path: Path) -> None:
    accepted, report = validate(book)
    assert accepted, report
    assert_move(book, tmp_path / "output.epub")


def test_stale_count(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    request = plan(book, output)
    request.operations[0] = request.operations[0].model_copy(
        update={"expected_references": 1}
    )
    with pytest.raises(EPUBError, match="Reference count"):
        execute(request)
    assert not output.exists()


@pytest.mark.parametrize(
    "extra",
    [
        '<script>var x = "old.png";</script>',
        '<img srcset="../Images/old.png 1x" alt="Cover"/>',
        "<p style=\"background: image-set('../Images/old.png' 1x)\">Text</p>",
    ],
)
def test_unknown_reference_blocks_move(book: Path, tmp_path: Path, extra: str) -> None:
    with ZipFile(book) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    with ZipFile(book, "w") as target:
        for info, data in entries:
            if info.filename == "OPS/Text/chapter.xhtml":
                data = data.replace(b"</body>", extra.encode() + b"</body>")
            target.writestr(info, data)
    output = tmp_path / "output.epub"
    refs = query_book(QueryRequest(source=str(book), kind="references", resource=IMAGE))
    assert refs.issues
    with pytest.raises(EPUBError, match="unresolved reference coverage"):
        execute(plan(book, output))
    assert not output.exists()


def test_collision(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    request = plan(book, output)
    request.operations[0] = request.operations[0].model_copy(
        update={"destination": "OPS/book.opf"}
    )
    with pytest.raises(EPUBError, match="Destination"):
        execute(request)
    assert not output.exists()


def test_stale_image_digest(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    request = plan(book, output)
    request.operations[0] = request.operations[0].model_copy(
        update={"expected_sha256": "0" * 64}
    )
    with pytest.raises(EPUBError, match="Resource digest"):
        execute(request)
    assert not output.exists()


@pytest.mark.parametrize(
    "selector",
    [
        'p[class~="chapter"]',
        'p[lang|="en"]',
        ":not([dir])",
        '[title="Book" i]',
        "a[href]",
        "img[src]",
        "p[id]",
        r'[epub\:type~="landmarks"]',
    ],
)
def test_independent_css_attribute_selector(
    book: Path, tmp_path: Path, selector: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    with ZipFile(book) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    extra = (selector + " { color: black; }").encode()
    with ZipFile(book, "w") as target:
        for info, data in entries:
            if info.filename == "OPS/Styles/main.css":
                data += b"\n" + extra
            target.writestr(info, data)
    refs = query_book(QueryRequest(source=str(book), kind="references", resource=IMAGE))
    assert not refs.issues
    assert_move(book, tmp_path / "renamed.epub")


@pytest.mark.parametrize("selector", ['img[src$=".png"]', "[*|href]", "[data-image]"])
def test_uri_dependent_selector_blocks_rename(
    book: Path, tmp_path: Path, selector: str
) -> None:
    with ZipFile(book) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    with ZipFile(book, "w") as target:
        for info, data in entries:
            if info.filename == "OPS/Styles/main.css":
                data += ("\n" + selector + " { color: black; }").encode()
            target.writestr(info, data)
    output = tmp_path / "renamed.epub"
    with pytest.raises(EPUBError, match="unresolved reference coverage"):
        execute(plan(book, output))
    assert not output.exists()


@pytest.mark.epubcheck
def test_relocate_stylesheet(book: Path, tmp_path: Path) -> None:
    source = "OPS/Styles/main.css"
    destination = "OPS/deeper/css/main.css"
    output = tmp_path / "css.epub"
    with ZipFile(book) as archive:
        sha = member_digest(archive, source)
    result = execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=path_digest(book),
            operations=[
                ResourceRename(
                    operation="resource.rename",
                    resource=source,
                    destination=destination,
                    expected_sha256=sha,
                    expected_references=2,
                )
            ],
        )
    )
    assert result.validated
    with ZipFile(output) as archive:
        assert source not in archive.namelist()
        assert b"../../Images/old.png" in archive.read(destination)
        assert b"../deeper/css/main.css" in archive.read("OPS/Text/chapter.xhtml")


@pytest.mark.epubcheck
def test_anchor_rename(book: Path, tmp_path: Path) -> None:
    source, output = tmp_path / "anchor.epub", tmp_path / "new.epub"
    chapter = "OPS/Text/chapter.xhtml"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                chapter: archive.read(chapter)
                .replace(b"<h1>", b'<h1 id="old">')
                .replace(b"</body>", b'<p><a href="#old">Link</a></p></body>'),
                "OPS/nav.xhtml": archive.read("OPS/nav.xhtml").replace(
                    b'Text/chapter.xhtml"', b'Text/chapter.xhtml#old"'
                ),
            },
        )
    original = path_digest(source)
    with ZipFile(source) as archive:
        sha = member_digest(archive, chapter)
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                AnchorRename(
                    operation="content.anchor_rename",
                    resource=chapter,
                    expected_sha256=sha,
                    expected_id="old",
                    value="new",
                    expected_references=2,
                )
            ],
        )
    )
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        assert b'id="new"' in archive.read(chapter)
        assert b'href="#new"' in archive.read(chapter)
        assert b'chapter.xhtml#new"' in archive.read("OPS/nav.xhtml")


@pytest.mark.epubcheck
def test_transform_image(book: Path, tmp_path: Path) -> None:
    with ZipFile(book) as archive:
        original = archive.read(IMAGE)
    operation = ImageTransform(
        operation="image.transform",
        resource=IMAGE,
        expected_sha256=sha256(original).hexdigest(),
        destination="OPS/Images/converted.jpg",
        id="converted",
        format="jpeg",
        quality=90,
        allow_lossy=True,
        width=20,
        height=30,
    )
    request = EditRequest(
        source=str(book),
        output=str(tmp_path / "converted.epub"),
        source_sha256=path_digest(book),
        operations=[operation],
    )
    result = execute(request)
    assert result.validated and result.changes[0].losses
    with ZipFile(request.output) as archive:
        assert archive.read(IMAGE) == original
        with Image.open(BytesIO(archive.read(operation.destination))) as image:
            assert image.size == (20, 30) and image.format == "JPEG"
    request.output = str(tmp_path / "rejected.epub")
    request.operations = [operation.model_copy(update={"allow_lossy": False})]
    with pytest.raises(EPUBError, match="explicit permission"):
        execute(request)


@pytest.mark.epubcheck
def test_anchor_idrefs_and_local_selectors(book: Path, tmp_path: Path) -> None:
    source, output = tmp_path / "idrefs.epub", tmp_path / "updated.epub"
    chapter = "OPS/Text/chapter.xhtml"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                chapter: archive.read(chapter)
                .replace(b"<h1>", b'<h1 id="old">')
                .replace(
                    b"</head>",
                    b"<style>#old, :is(#old) { color: #fff; }</style></head>",
                )
                .replace(
                    b"</body>",
                    b'<p id="other">Other</p><p aria-labelledby="old other" '
                    b'aria-describedby="old">Text</p><a href="#old">Link</a></body>',
                ),
            },
        )
    original = path_digest(source)
    with ZipFile(source) as archive:
        sha = member_digest(archive, chapter)
    refs = query_book(
        QueryRequest(source=str(source), kind="references", resource=chapter)
    )
    matching = [ref for ref in refs.references if ref.fragment == "old"]
    assert len(matching) == 5
    assert {ref.attribute for ref in matching} == {
        "aria-labelledby",
        "aria-describedby",
        "css.id-selector",
        "href",
    }
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                AnchorRename(
                    operation="content.anchor_rename",
                    resource=chapter,
                    expected_sha256=sha,
                    expected_id="old",
                    value="new",
                    expected_references=len(matching),
                )
            ],
        )
    )
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        data = archive.read(chapter)
        assert b'id="new"' in data
        assert b'aria-labelledby="new other"' in data
        assert b'aria-describedby="new"' in data
        assert b"#new, :is(#new)" in data
        assert b"color: #fff" in data
        assert b'href="#new"' in data
        assert archive.read("OPS/Styles/main.css") == CSS.encode()


def test_shared_css_anchor_rejected(book: Path, tmp_path: Path) -> None:
    source, output = tmp_path / "shared.epub", tmp_path / "updated.epub"
    chapter = "OPS/Text/chapter.xhtml"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                chapter: archive.read(chapter).replace(b"<h1>", b'<h1 id="old">'),
                "OPS/Styles/main.css": CSS.encode() + b"\n#old { color: red; }",
                "OPS/nav.xhtml": archive.read("OPS/nav.xhtml")
                .replace(
                    b"</head>",
                    b'<link rel="stylesheet" href="Styles/main.css"/></head>',
                )
                .replace(b"<body>", b'<body id="old">'),
            },
        )
    with ZipFile(source) as archive:
        sha = member_digest(archive, chapter)
    with pytest.raises(EPUBError, match="unresolved reference coverage"):
        execute(
            EditRequest(
                source=str(source),
                output=str(output),
                source_sha256=path_digest(source),
                operations=[
                    AnchorRename(
                        operation="content.anchor_rename",
                        resource=chapter,
                        expected_sha256=sha,
                        expected_id="old",
                        value="new",
                        expected_references=0,
                    )
                ],
            )
        )
    assert not output.exists()


@pytest.mark.parametrize(
    "namespace",
    ['"http://www.idpf.org/2007/ops"', 'url("http://www.idpf.org/2007/ops")'],
)
def test_epub_type_selector(
    book: Path, tmp_path: Path, namespace: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    with ZipFile(book) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    with ZipFile(book, "w") as target:
        for info, data in entries:
            if info.filename == "OPS/Styles/main.css":
                data = (
                    f"@namespace e {namespace};\n"
                    '@media screen { [e|type~="chapter"] { color: black; } }\n'
                ).encode() + data
            target.writestr(info, data)
    refs = query_book(QueryRequest(source=str(book), kind="references", resource=IMAGE))
    assert not refs.issues
    assert_move(book, tmp_path / "renamed.epub")


@pytest.mark.epubcheck
def test_anchor_nested_local_selector(book: Path, tmp_path: Path) -> None:
    source, output = tmp_path / "nested.epub", tmp_path / "updated.epub"
    chapter = "OPS/Text/chapter.xhtml"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                chapter: archive.read(chapter)
                .replace(b"<h1>", b'<h1 id="old">')
                .replace(
                    b"</head>",
                    b"<style>@media screen { #old { color: red; } }</style></head>",
                ),
            },
        )
    original = path_digest(source)
    with ZipFile(source) as archive:
        sha = member_digest(archive, chapter)
    refs = query_book(
        QueryRequest(source=str(source), kind="references", resource=chapter)
    )
    assert len([ref for ref in refs.references if ref.fragment == "old"]) == 1
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                AnchorRename(
                    operation="content.anchor_rename",
                    resource=chapter,
                    expected_sha256=sha,
                    expected_id="old",
                    value="new",
                    expected_references=1,
                )
            ],
        )
    )
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        assert b"@media screen { #new { color: red; } }" in archive.read(chapter)


@pytest.mark.epubcheck
def test_exclusive_external_css_anchor(book: Path, tmp_path: Path) -> None:
    source, output = tmp_path / "exclusive.epub", tmp_path / "updated.epub"
    chapter = "OPS/Text/chapter.xhtml"
    stylesheet = "OPS/Styles/main.css"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {
                chapter: archive.read(chapter).replace(b"<h1>", b'<h1 id="old">'),
                stylesheet: CSS.encode() + b"\n@media screen { #old { color: red; } }",
            },
        )
    original = path_digest(source)
    with ZipFile(source) as archive:
        sha = member_digest(archive, chapter)
    refs = query_book(
        QueryRequest(source=str(source), kind="references", resource=chapter)
    )
    matching = [ref for ref in refs.references if ref.fragment == "old"]
    assert len(matching) == 1
    assert matching[0].source == stylesheet
    assert matching[0].attribute == "css.id-selector"
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                AnchorRename(
                    operation="content.anchor_rename",
                    resource=chapter,
                    expected_sha256=sha,
                    expected_id="old",
                    value="new",
                    expected_references=1,
                )
            ],
        )
    )
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        assert b'id="new"' in archive.read(chapter)
        assert b"@media screen { #new { color: red; } }" in archive.read(stylesheet)


@pytest.mark.parametrize("imported", [False, True])
@pytest.mark.epubcheck
def test_shared_css_without_conflicting_ids(
    book: Path, tmp_path: Path, imported: bool
) -> None:
    source, output = tmp_path / "shared.epub", tmp_path / "updated.epub"
    chapter = "OPS/Text/chapter.xhtml"
    stylesheet = "OPS/Styles/main.css"
    imported_css = "OPS/Styles/imported.css"
    with ZipFile(book) as archive:
        opf = next(name for name in archive.namelist() if name.endswith(".opf"))
        replacements = {
            chapter: archive.read(chapter).replace(b"<h1>", b'<h1 id="old">'),
            "OPS/nav.xhtml": archive.read("OPS/nav.xhtml").replace(
                b"</head>",
                b'<link rel="stylesheet" href="Styles/main.css"/></head>',
            ),
            stylesheet: CSS.encode() + b"\n#old { color: red; }",
        }
        if imported:
            replacements[stylesheet] = b'@import "imported.css";\n' + CSS.encode()
            replacements[opf] = archive.read(opf).replace(
                b"</manifest>",
                b'<item id="imported" href="Styles/imported.css" media-type="text/css"/>'
                b"</manifest>",
            )
        write_candidate(
            archive,
            source,
            replacements,
            additions={imported_css: b"#old { color: red; }"} if imported else {},
        )
    original = path_digest(source)
    with ZipFile(source) as archive:
        sha = member_digest(archive, chapter)
    refs = query_book(
        QueryRequest(source=str(source), kind="references", resource=chapter)
    )
    matching = [ref for ref in refs.references if ref.fragment == "old"]
    assert len(matching) == 1
    assert matching[0].source == (imported_css if imported else stylesheet)
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                AnchorRename(
                    operation="content.anchor_rename",
                    resource=chapter,
                    expected_sha256=sha,
                    expected_id="old",
                    value="new",
                    expected_references=1,
                )
            ],
        )
    )
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        assert b"#new { color: red; }" in archive.read(
            imported_css if imported else stylesheet
        )


def test_reference_scan_collects_ids_only_when_requested(book: Path) -> None:
    with ZipFile(book) as archive:
        package = Package(archive)
        plain = ReferenceScan(package, count_targets={IMAGE})
        plain.run()
        scoped = ReferenceScan(
            package, count_targets={IMAGE}, collect_document_ids=True
        )
        scoped.run()
        assert plain.counts == scoped.counts
        assert plain.issues == scoped.issues
        assert not plain.document_ids
        assert scoped.document_ids
        checked = check_references(package)
        assert not checked.references and checked.request is None


def test_rename_rejects_oversized_css(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = path_digest(book)
    output = tmp_path / "oversized.epub"
    request = plan(book, output)
    monkeypatch.setattr("epubkit.tools.css.syntax.MAX_XML_BYTES", len(CSS.encode()))
    with pytest.raises(EPUBError) as error:
        execute(request)
    assert error.value.code == "INCOMPLETE_REFERENCES"
    assert "Edited CSS exceeds byte limit" in str(error.value.details)
    assert not output.exists() and path_digest(book) == original


@pytest.mark.parametrize("fragment", ["bad%2", "%FF"])
def test_invalid_fragment_blocks_relocation(
    book: Path, tmp_path: Path, fragment: str
) -> None:
    source = tmp_path / "bad-fragment.epub"
    resource = "OPS/Text/chapter.xhtml"
    with ZipFile(book) as archive:
        changed = archive.read(resource).replace(
            b"</body>", f'<a href="#{fragment}">Bad</a></body>'.encode()
        )
        write_candidate(archive, source, {resource: changed})
    original = path_digest(source)
    refs = query_book(QueryRequest(source=str(source), kind="references"))
    assert refs.issues
    output = tmp_path / "relocated.epub"
    with pytest.raises(EPUBError) as error:
        execute(plan(source, output))
    assert error.value.code == "INCOMPLETE_REFERENCES"
    assert not output.exists() and path_digest(source) == original


@pytest.mark.parametrize(
    "existing",
    ["OPS/ART/NEW.PNG", "OPS/Art/New.png/child", "OPS/ART"],
)
def test_rename_rejects_casefold_path_collision(
    book: Path, tmp_path: Path, existing: str
) -> None:
    source = tmp_path / "collision.epub"
    with ZipFile(book) as archive:
        write_candidate(archive, source, {}, additions={existing: b"conflict"})
    original = path_digest(source)
    output = tmp_path / "renamed.epub"
    request = plan(source, output)
    request.operations[0] = request.operations[0].model_copy(
        update={"destination": "OPS/Art/new.png"}
    )
    with pytest.raises(EPUBError) as error:
        execute(request)
    assert error.value.code == "OUTPUT_CONFLICT"
    assert not output.exists() and path_digest(source) == original


def test_rename_allows_case_only_change(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    original = path_digest(book)
    output = tmp_path / "renamed.epub"
    request = plan(book, output)
    destination = "OPS/Images/OLD.png"
    request.operations[0] = request.operations[0].model_copy(
        update={"destination": destination}
    )
    assert execute(request).validated
    with ZipFile(book) as before, ZipFile(output) as after:
        assert IMAGE not in after.namelist()
        assert before.read(IMAGE) == after.read(destination)
    assert path_digest(book) == original


def test_reference_count_only(book: Path) -> None:
    request = QueryRequest(
        source=str(book), kind="references", resource=IMAGE, count_only=True
    )
    result = query_book(request)
    assert result.total == 4 and result.coverage_complete
    assert result.references == [] and result.next_offset is None
    request.offset = 1
    with pytest.raises(EPUBError, match="Count-only"):
        query_book(request)


@pytest.mark.parametrize(
    "href",
    ["https://example.org/page#fragment", "mailto:editor@example.org", "tel:123"],
)
def test_resource_rename_preserves_static_hyperlink(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, href: str
) -> None:
    with ZipFile(book) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    link = f'<a href="{href}">External</a>'.encode()
    with ZipFile(book, "w") as target:
        for info, data in entries:
            if info.filename == "OPS/Text/chapter.xhtml":
                data = data.replace(b"</body>", link + b"</body>")
            target.writestr(info, data)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    output = tmp_path / "output.epub"
    assert_move(book, output)
    with ZipFile(output) as archive:
        assert link in archive.read("OPS/Text/chapter.xhtml")


def test_external_accessibility_report_survives_resource_rename(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    metadata = (
        b'<meta property="a11y:certifiedBy" id="evaluator">Test evaluator</meta>'
        b'<link rel="a11y:certifierReport" refines="#evaluator" '
        b'href="https://example.org/report"/>'
    )
    with ZipFile(book) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    with ZipFile(book, "w") as target:
        for info, data in entries:
            if info.filename == "OPS/book.opf":
                data = data.replace(b"</metadata>", metadata + b"</metadata>")
            target.writestr(info, data)
    references = query_book(QueryRequest(source=str(book), kind="references"))
    assert references.coverage_complete is True
    assert any(
        row.href == "https://example.org/report" and row.status == "external"
        for row in references.references
    )
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    output = tmp_path / "output.epub"
    assert_move(book, output)
    with ZipFile(output) as archive:
        assert b'href="https://example.org/report"' in archive.read("OPS/book.opf")


def test_remote_image_still_blocks_relocation(book: Path, tmp_path: Path) -> None:
    with ZipFile(book) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    with ZipFile(book, "w") as target:
        for info, data in entries:
            if info.filename == "OPS/Text/chapter.xhtml":
                data = data.replace(
                    b"</body>", b'<img src="https://example.org/a.png"/></body>'
                )
            target.writestr(info, data)
    references = query_book(QueryRequest(source=str(book), kind="references"))
    assert references.coverage_complete is False
    assert any(row.status == "external" for row in references.references)
    with ZipFile(book) as archive:
        scan = ReferenceScan(Package(archive))
        scan.run()
        assert scan.issues == references.issues
    output = tmp_path / "output.epub"
    before = path_digest(book)
    with pytest.raises(EPUBError, match="unresolved reference coverage"):
        execute(plan(book, output))
    assert not output.exists() and path_digest(book) == before


def test_reference_batch_rejects_invalid_page_before_scan(
    book: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_scan(scan: ReferenceScan) -> None:
        pytest.fail("Invalid batch must not start reference scanning")

    monkeypatch.setattr(ReferenceScan, "run", unexpected_scan)
    request = BatchQuery(
        operation="query.batch",
        source=str(book),
        queries=[
            QueryOptions(kind="references", resource=IMAGE),
            QueryOptions(kind="references", resource=IMAGE, count_only=True, offset=1),
        ],
    )
    with pytest.raises(EPUBError) as failure:
        query_batch(request)
    assert failure.value.code == "INVALID_QUERY"
    assert failure.value.details == {"query_index": 1}


def test_reference_batch_reuses_scan(
    book: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    queries = [
        QueryOptions(kind="references", resource=IMAGE, limit=2),
        QueryOptions(kind="references", resource=IMAGE, offset=2, limit=2),
        QueryOptions(kind="references", resource=IMAGE, count_only=True),
    ]
    expected = [
        query_book(QueryRequest(source=str(book), **options.model_dump())).model_dump()
        for options in queries
    ]
    calls = []
    original = ReferenceScan.run

    def run(scan: ReferenceScan) -> None:
        calls.append(scan)
        original(scan)

    monkeypatch.setattr(ReferenceScan, "run", run)
    result = query_batch(
        BatchQuery(operation="query.batch", source=str(book), queries=queries)
    )
    assert result["results"] == expected
    assert len(calls) == 1


@pytest.mark.parametrize("pixel", [(1, 2, 4, 0), (1, 2, 3, 1)])
def test_lossless_pixels_include_transparent_color_and_alpha(
    pixel: tuple[int, int, int, int],
) -> None:
    with (
        Image.new("RGBA", (1, 1), (1, 2, 3, 0)) as original,
        original.copy() as identical,
        Image.new("RGBA", (1, 1), pixel) as changed,
    ):
        verify_lossless_pixels(original, identical)
        with pytest.raises(EPUBError, match="changed decoded pixels"):
            verify_lossless_pixels(original, changed)
