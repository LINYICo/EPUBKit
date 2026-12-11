from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from epubkit.book.archive import (
    MIMETYPE,
    check_archive,
    member_digest,
    path_digest,
    write_candidate,
)
from epubkit.book.package import etree
from epubkit.engine import inspect_book, query_book
from epubkit.models import (
    ChapterMerge,
    ChapterSplit,
    EditRequest,
    EPUBError,
    IdentifierReplace,
    MetadataNodeEdit,
    NodeInfo,
    QueryRequest,
    TextLocation,
    TextRangeReplace,
)
from epubkit.tools.content.document import node_sha256
from epubkit.transaction import execute

CONTAINER = b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
OPF = b'<package xmlns="http://www.idpf.org/2007/opf" xmlns:opf="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0" unique-identifier="uid"><metadata><dc:identifier id="uid">urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13</dc:identifier><dc:title>Book</dc:title><dc:language>en</dc:language><dc:creator opf:role="aut" opf:file-as="Author, A">A Author</dc:creator></metadata><manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine toc="ncx"><itemref idref="chapter"/></spine></package>'
NCX = b'<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="en"><head><meta name="dtb:uid" content="urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13"/><meta name="dtb:depth" content="2"/><meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head><docTitle><text>Book</text></docTitle><navMap><navPoint id="chapter" playOrder="1"><navLabel><text>Chapter</text></navLabel><content src="chapter.xhtml"/><navPoint id="section" playOrder="2"><navLabel><text>Section</text></navLabel><content src="chapter.xhtml#section"/></navPoint></navPoint></navMap></ncx>'
XHTML = b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en"><head><title>Chapter</title></head><body><h1>Chapter</h1><p id="section">Text</p></body></html>'


def legacy(
    path: Path,
    *,
    bad_mime: bool = False,
    opf: bytes = OPF,
    ncx: bytes = NCX,
    xhtml: bytes = XHTML,
) -> None:
    with ZipFile(path, "w") as archive:
        if bad_mime:
            archive.writestr("META-INF/container.xml", CONTAINER)
            archive.writestr("mimetype", MIMETYPE, compress_type=ZIP_DEFLATED)
        else:
            archive.writestr("mimetype", MIMETYPE, compress_type=ZIP_STORED)
            archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", opf)
        archive.writestr("OPS/toc.ncx", ncx)
        archive.writestr("OPS/chapter.xhtml", xhtml)


def upgrade_request(source: Path, output: Path) -> EditRequest:
    return EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source),
        operations=[],
    )


def assert_upgrade(tmp_path: Path, bad_mime: bool = False) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, bad_mime=bad_mime)
    original = path_digest(source)
    if bad_mime:
        with pytest.raises(EPUBError, match="mimetype"):
            inspect_book(source)
        assert inspect_book(source, repairable=True).container_issue is not None
    result = execute(upgrade_request(source, output))
    assert (
        result.validated
        and result.version == "3.0"
        and result.target_standard == "EPUB 3.3"
    )
    assert result.published and path_digest(source) == original
    assert any(change.field == "publication.upgrade" for change in result.changes)
    with ZipFile(output) as archive:
        check_archive(archive)
        assert archive.read("OPS/chapter.xhtml") == XHTML
        assert archive.read("OPS/toc.ncx") == NCX
        assert b'property="role"' in archive.read("OPS/book.opf")
        assert b'property="file-as"' in archive.read("OPS/book.opf")
        assert b"chapter.xhtml#section" in archive.read("OPS/epubkit-nav.xhtml")
    entries = query_book(QueryRequest(source=str(output), kind="navigation")).navigation
    assert [
        (entry.label, entry.depth) for entry in entries if entry.format == "nav"
    ] == [("Chapter", 0), ("Section", 1)]


@pytest.mark.epubcheck
@pytest.mark.parametrize("bad_mime", [False, True])
def test_upgrade_with_real_epubcheck(tmp_path: Path, bad_mime: bool) -> None:
    assert_upgrade(tmp_path, bad_mime)


def test_missing_identifier(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, opf=OPF.replace(b'unique-identifier="uid"', b""))
    with pytest.raises(EPUBError, match="unique identifier"):
        execute(upgrade_request(source, output))
    assert not output.exists()


def test_upgrade_requires_strict_validation(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source)
    request = upgrade_request(source, output)
    request.allow_existing_errors = True
    with pytest.raises(EPUBError, match="strict EPUB 3.3"):
        execute(request)
    assert not output.exists()


def test_disable_container_repair(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, bad_mime=True)
    request = upgrade_request(source, output)
    request.repair_mimetype = False
    with pytest.raises(EPUBError, match="mimetype"):
        execute(request)
    assert not output.exists()


def metadata_nodes(source: Path) -> list[NodeInfo]:
    return query_book(
        QueryRequest(source=str(source), kind="metadata", limit=100)
    ).nodes


def apply_metadata(
    source: Path, output: Path, operation: MetadataNodeEdit | IdentifierReplace
) -> Path:
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=path_digest(source),
            operations=[operation],
        )
    )
    assert result.validated and result.published
    return output


def exercise_metadata(tmp_path: Path) -> None:
    source, modern = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source)
    execute(upgrade_request(source, modern))
    original = path_digest(modern)
    entries = metadata_nodes(modern)
    creator = next(
        node
        for node in entries
        if node.tag == "{http://purl.org/dc/elements/1.1/}creator"
    )
    assert creator.markup is not None
    creator_id = etree.fromstring(creator.markup.encode()).get("id")
    assert creator_id
    parent = entries[0]
    opf = "http://www.idpf.org/2007/opf"
    markup = f'<meta xmlns="{opf}" property="role" refines="#{creator_id}" scheme="marc:relators">edt</meta>'
    added = apply_metadata(
        modern,
        tmp_path / "added.epub",
        MetadataNodeEdit(
            operation="metadata.node_add",
            path=parent.path,
            expected_sha256=parent.sha256,
            position=parent.children,
            markup=markup,
        ),
    )
    target = next(
        node
        for node in metadata_nodes(added)
        if node.tag == f"{{{opf}}}meta" and node.markup and ">edt</" in node.markup
    )
    replaced = apply_metadata(
        added,
        tmp_path / "replaced.epub",
        MetadataNodeEdit(
            operation="metadata.node_replace",
            path=target.path,
            expected_sha256=target.sha256,
            markup=markup.replace(">edt<", ">trl<"),
        ),
    )
    target = next(
        node
        for node in metadata_nodes(replaced)
        if node.tag == f"{{{opf}}}meta" and node.markup and ">trl</" in node.markup
    )
    removed = apply_metadata(
        replaced,
        tmp_path / "removed.epub",
        MetadataNodeEdit(
            operation="metadata.node_remove",
            path=target.path,
            expected_sha256=target.sha256,
        ),
    )
    new_uid = "urn:uuid:94acc236-0c16-4635-8a01-8864b16187d7"
    final = apply_metadata(
        removed,
        tmp_path / "identifier.epub",
        IdentifierReplace(
            operation="metadata.identifier_replace",
            id="uid",
            expected="urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13",
            value=new_uid,
        ),
    )
    assert inspect_book(final).metadata["identifier"] == [new_uid]
    assert path_digest(modern) == original
    with ZipFile(modern) as before, ZipFile(final) as after:
        assert before.read("OPS/chapter.xhtml") == after.read("OPS/chapter.xhtml")
        assert before.read("OPS/epubkit-nav.xhtml") == after.read(
            "OPS/epubkit-nav.xhtml"
        )
        assert new_uid.encode() in after.read("OPS/toc.ncx")
        assert b">trl</" not in after.read("OPS/book.opf")


@pytest.mark.epubcheck
def test_metadata_edits_with_epubcheck(tmp_path: Path) -> None:
    exercise_metadata(tmp_path)


def test_metadata_stale_and_missing_refinement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source, modern = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source)
    execute(upgrade_request(source, modern))
    parent = metadata_nodes(modern)[0]
    operation = MetadataNodeEdit(
        operation="metadata.node_add",
        path=parent.path,
        expected_sha256=parent.sha256,
        position=parent.children,
        markup='<meta xmlns="http://www.idpf.org/2007/opf" property="file-as" refines="#missing">Author</meta>',
    )
    output = tmp_path / "bad.epub"
    with pytest.raises(EPUBError, match="Refines"):
        apply_metadata(modern, output, operation)
    with pytest.raises(EPUBError, match="digest differs"):
        apply_metadata(
            modern, output, operation.model_copy(update={"expected_sha256": "0" * 64})
        )
    assert not output.exists()


@pytest.mark.parametrize(
    ("old", "field"),
    [
        (b' lang="en"', "publication.xhtml_lang"),
        (b' xml:lang="en"', "publication.xhtml_xml_lang"),
    ],
)
@pytest.mark.epubcheck
def test_legacy_language_normalization(tmp_path: Path, old: bytes, field: str) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, xhtml=XHTML.replace(old, b""))
    original = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.validated and path_digest(source) == original
    assert any(change.field == field for change in result.changes)
    with ZipFile(output) as archive:
        data = archive.read("OPS/chapter.xhtml")
        assert b'xml:lang="en"' in data and b' lang="en"' in data


@pytest.mark.epubcheck
def test_legacy_uri_identifier(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        opf=OPF.replace(
            b"</metadata>",
            b'<dc:identifier opf:scheme="URI">https://www.gutenberg.org/ebooks/84'
            b"</dc:identifier></metadata>",
        ),
    )
    original = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        data = archive.read("OPS/book.opf")
        assert b"https://www.gutenberg.org/ebooks/84" in data
        assert b'property="identifier-type"' in data
        assert b">URI</meta>" in data
        assert b'opf:scheme="URI"' not in data


@pytest.mark.epubcheck
def test_legacy_publication_date(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        opf=OPF.replace(
            b"</metadata>",
            b'<dc:date opf:event="publication">1818-01-01</dc:date></metadata>',
        ),
    )
    original = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        data = archive.read("OPS/book.opf")
        assert b"<dc:date>1818-01-01</dc:date>" in data
        assert b"opf:event" not in data


def test_unknown_legacy_date_event(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        opf=OPF.replace(
            b"</metadata>",
            b'<dc:date opf:event="unknown">1818</dc:date></metadata>',
        ),
    )
    original = path_digest(source)
    with pytest.raises(EPUBError, match="Unsupported legacy metadata attribute"):
        execute(upgrade_request(source, output))
    assert not output.exists() and path_digest(source) == original


@pytest.mark.parametrize("event", ["creation", "conversion"])
@pytest.mark.epubcheck
def test_legacy_creation_date(tmp_path: Path, event: str) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        opf=OPF.replace(
            b"</metadata>",
            (
                '<dc:date opf:event="publication">1818-01-01</dc:date>'
                f'<dc:date id="created" opf:event="{event}">2020-01-01</dc:date>'
                "</metadata>"
            ).encode(),
        ),
    )
    original = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read("OPS/book.opf"))
        nodes = root.xpath("//*[@id='created']")
        assert len(nodes) == 1
        assert nodes[0].get("property") == "dcterms:created"
        assert nodes[0].text == "2020-01-01"
        assert b"<dc:date>1818-01-01</dc:date>" in archive.read("OPS/book.opf")
        assert b"opf:event" not in archive.read("OPS/book.opf")


@pytest.mark.parametrize("auxiliary", [False, True])
@pytest.mark.epubcheck
def test_dual_navigation_chapter_split_merge(tmp_path: Path, auxiliary: bool) -> None:
    source, modern = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source)
    original = path_digest(source)
    assert execute(upgrade_request(source, modern)).validated
    chapter, destination = "OPS/chapter.xhtml", "OPS/parts/new.xhtml"
    if auxiliary:
        expanded = tmp_path / "auxiliary.epub"
        with ZipFile(modern) as archive:
            ncx = (
                archive.read("OPS/toc.ncx")
                .replace(
                    b"</ncx>",
                    b"<pageList><navLabel><text>Pages</text></navLabel>"
                    b'<pageTarget id="page-1" type="normal" value="1" playOrder="2">'
                    b"<navLabel><text>1</text></navLabel>"
                    b'<content src="chapter.xhtml#section"/></pageTarget></pageList>'
                    b'<navList id="extras"><navLabel><text>Extras</text></navLabel>'
                    b'<navTarget id="extra-1" playOrder="2">'
                    b"<navLabel><text>Extra</text></navLabel>"
                    b'<content src="chapter.xhtml#section"/></navTarget></navList></ncx>',
                )
                .replace(
                    b'name="dtb:totalPageCount" content="0"',
                    b'name="dtb:totalPageCount" content="1"',
                )
                .replace(
                    b'name="dtb:maxPageNumber" content="0"',
                    b'name="dtb:maxPageNumber" content="1"',
                )
            )
            write_candidate(archive, expanded, {"OPS/toc.ncx": ncx})
        modern = expanded
    split = tmp_path / "split.epub"
    with ZipFile(modern) as archive:
        digest = member_digest(archive, chapter)
    assert execute(
        EditRequest(
            source=str(modern),
            source_sha256=path_digest(modern),
            output=str(split),
            operations=[
                ChapterSplit(
                    operation="chapter.split",
                    resource=chapter,
                    expected_sha256=digest,
                    expected_order=["chapter"],
                    boundary=1,
                    destination=destination,
                    id="chapter-split",
                    title="Split",
                    migrate_references=True,
                )
            ],
        )
    ).validated
    entries = query_book(QueryRequest(source=str(split), kind="navigation")).navigation
    for kind in ("nav", "ncx"):
        assert [
            (entry.label, entry.depth) for entry in entries if entry.format == kind
        ] == [("Chapter", 0), ("Split", 0), ("Section", 1)]
    with ZipFile(split) as archive:
        first_sha = member_digest(archive, chapter)
        following_sha = member_digest(archive, destination)
        if auxiliary:
            root = etree.fromstring(archive.read("OPS/toc.ncx"))
            targets = root.xpath("//*[@id='section' or @id='page-1' or @id='extra-1']")
            assert len(targets) == 3
            assert {node.get("playOrder") for node in targets} == {"3"}
            assert all(
                node.xpath("./*[local-name()='content']/@src")
                == ["parts/new.xhtml#section"]
                for node in targets
            )
    merged = tmp_path / "merged.epub"
    assert execute(
        EditRequest(
            source=str(split),
            source_sha256=path_digest(split),
            output=str(merged),
            operations=[
                ChapterMerge(
                    operation="chapter.merge",
                    resource=chapter,
                    expected_sha256=first_sha,
                    following=destination,
                    following_sha256=following_sha,
                    expected_order=["chapter", "chapter-split"],
                    migrate_references=True,
                )
            ],
        )
    ).validated
    with ZipFile(merged) as archive:
        assert destination not in archive.namelist()
        assert b"chapter.xhtml#section" in archive.read("OPS/toc.ncx")
        assert b"chapter.xhtml#section" in archive.read("OPS/epubkit-nav.xhtml")
        if auxiliary:
            root = etree.fromstring(archive.read("OPS/toc.ncx"))
            targets = root.xpath("//*[@id='section' or @id='page-1' or @id='extra-1']")
            assert {node.get("playOrder") for node in targets} == {"2"}
            assert all(
                node.xpath("./*[local-name()='content']/@src")
                == ["chapter.xhtml#section"]
                for node in targets
            )
    assert path_digest(source) == original


@pytest.mark.epubcheck
def test_legacy_table_summary_and_typed_subject(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        opf=OPF.replace(
            b"<dc:language>en</dc:language>",
            b'<dc:language xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            b'xmlns:dcterms="http://purl.org/dc/terms/" xsi:type="dcterms:RFC4646">'
            b"en</dc:language>",
        ).replace(
            b"</metadata>",
            b'<dc:subject xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            b'xmlns:dcterms="http://purl.org/dc/terms/" xsi:type="dcterms:LCC">PR'
            b"</dc:subject></metadata>",
        ),
        xhtml=XHTML.replace(
            b"</body>",
            b'<table summary="Chapter data"><tr><td>Data</td></tr></table></body>',
        ),
    )
    original = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        opf = archive.read("OPS/book.opf")
        chapter = archive.read("OPS/chapter.xhtml")
        assert b"xsi:type=" not in opf
        assert b">en</dc:language>" in opf
        assert b'property="authority"' in opf and b">LCC</meta>" in opf
        assert b'property="term"' in opf and b">PR</meta>" in opf
        assert b'aria-description="Chapter data"' in chapter
        assert b" summary=" not in chapter


@pytest.mark.epubcheck
def test_text_range_with_real_epubcheck(tmp_path: Path) -> None:
    source, modern = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        xhtml=XHTML.replace(
            b'<p id="section">Text</p>',
            b'<p id="section">One <em>two</em> three</p>',
        ),
    )
    assert execute(upgrade_request(source, modern)).validated
    resource = "OPS/chapter.xhtml"
    with ZipFile(modern) as archive:
        root = etree.fromstring(archive.read(resource))
        paragraph = root.xpath("//*[@id='section']")[0]
    output = tmp_path / "edited.epub"
    original = path_digest(modern)
    result = execute(
        EditRequest(
            source=str(modern),
            output=str(output),
            source_sha256=original,
            operations=[
                TextRangeReplace(
                    operation="content.replace_range",
                    resource=resource,
                    container_path=[2, 2],
                    expected_sha256=node_sha256(paragraph),
                    start=TextLocation(resource=resource, path=[2, 2], slot="text"),
                    start_offset=0,
                    end=TextLocation(resource=resource, path=[2, 2, 1], slot="text"),
                    end_offset=3,
                    expected="One two",
                    value="New",
                )
            ],
        )
    )
    assert result.validated and path_digest(modern) == original
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read(resource))
        paragraph = root.xpath("//*[@id='section']")[0]
        assert "".join(paragraph.itertext()) == "New three"
        assert paragraph[0].tag.endswith("}em")


@pytest.mark.parametrize("valid", [True, False])
@pytest.mark.epubcheck
def test_cross_block_text_range(tmp_path: Path, valid: bool) -> None:
    source, modern = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        xhtml=XHTML.replace(
            b'<p id="section">Text</p>',
            b'<p id="section">One <em>two</em></p>\n'
            b'<p id="next">Three <strong>four</strong></p>',
        ),
    )
    assert execute(upgrade_request(source, modern)).validated
    resource = "OPS/chapter.xhtml"
    with ZipFile(modern) as archive:
        root = etree.fromstring(archive.read(resource))
        body = root.xpath("//*[local-name()='body']")[0]
    output = tmp_path / "edited.epub"
    original = path_digest(modern)
    request = EditRequest(
        source=str(modern),
        output=str(output),
        source_sha256=original,
        operations=[
            TextRangeReplace(
                operation="content.replace_range",
                across_blocks=True,
                resource=resource,
                container_path=[2],
                expected_sha256=node_sha256(body),
                start=TextLocation(resource=resource, path=[2, 2, 1], slot="text"),
                start_offset=0,
                end=TextLocation(resource=resource, path=[2, 3], slot="text"),
                end_offset=5,
                expected="two\nThree" if valid else "two Three",
                value="New",
            )
        ],
    )
    if not valid:
        with pytest.raises(EPUBError, match="expected value"):
            execute(request)
        assert not output.exists() and path_digest(modern) == original
        return
    assert execute(request).validated and path_digest(modern) == original
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read(resource))
        first = root.xpath("//*[@id='section']")[0]
        second = root.xpath("//*[@id='next']")[0]
        assert "".join(first.itertext()) == "One New"
        assert "".join(second.itertext()) == " four"
        assert first.tail == "\n"
        assert first[0].tag.endswith("}em")
        assert second[0].tag.endswith("}strong")


@pytest.mark.parametrize(
    "href",
    [
        b"chapter.xhtml#bad%2",
        b"chapter.xhtml#%FF",
        b"chap&#x9;ter.xhtml",
        b"chapter%ZZ.xhtml",
        b"//example.com/chapter.xhtml",
    ],
)
def test_legacy_navigation_invalid_uri(tmp_path: Path, href: bytes) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, ncx=NCX.replace(b"chapter.xhtml#section", href))
    original = path_digest(source)
    with pytest.raises(EPUBError, match="Unsupported legacy navigation URI") as error:
        execute(upgrade_request(source, output))
    assert error.value.code == "UPGRADE_REQUIRED_REPAIR"
    assert not output.exists() and path_digest(source) == original


def test_legacy_navigation_encoded_fragment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        ncx=NCX.replace(b"chapter.xhtml#section", b"chapter.xhtml#%E7%AB%A0"),
        xhtml=XHTML.replace(b'id="section"', 'id="章"'.encode()),
    )
    original = path_digest(source)
    assert execute(upgrade_request(source, output)).validated
    with ZipFile(output) as archive:
        assert b"chapter.xhtml#%E7%AB%A0" in archive.read("OPS/epubkit-nav.xhtml")
    assert path_digest(source) == original


@pytest.mark.epubcheck
def test_known_https_xhtml_doctype_migration(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    doctype = (
        b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
        b'"https://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
    )
    legacy(source, xhtml=doctype + XHTML)
    before = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.published and result.validated
    assert path_digest(source) == before
    with ZipFile(output) as archive:
        assert b"<!DOCTYPE html>" in archive.read("OPS/chapter.xhtml")
        assert b"https://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd" not in archive.read(
            "OPS/chapter.xhtml"
        )


def test_legacy_xml_diagnostic_identifies_resource(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, xhtml=b"<html><broken></html>")
    before = path_digest(source)
    with pytest.raises(EPUBError) as failure:
        execute(upgrade_request(source, output))
    assert failure.value.code == "INVALID_XML"
    details = failure.value.details
    assert details is not None
    assert details["stage"] == "xhtml"
    assert details["resource"] == "OPS/chapter.xhtml"
    assert isinstance(details["line"], int)
    assert not output.exists() and path_digest(source) == before


@pytest.mark.epubcheck
def test_legacy_modification_date_preserves_source_history(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        opf=OPF.replace(
            b"</metadata>",
            b'<dc:date id="historical" opf:event="modification">2015-03-03</dc:date>'
            b'<dc:date opf:event="modification">2016-01-02</dc:date></metadata>',
        ),
    )
    original = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.validated and result.published and path_digest(source) == original
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read("OPS/book.opf"))
        primary = root.xpath("//*[local-name()='meta'][@property='dcterms:modified']")
        historical = root.xpath(
            "//*[local-name()='meta'][@property='schema:dateModified']"
        )
        assert len(primary) == 1 and primary[0].text.endswith("Z")
        assert primary[0].get("refines") is None
        assert [node.text for node in historical] == ["2015-03-03", "2016-01-02"]
        assert historical[0].get("id") == "historical"
        refines = historical[0].get("refines")
        assert refines == historical[1].get("refines")
        assert root.xpath(
            "//*[local-name()='source'][@id=$identifier]/text()",
            identifier=refines[1:],
        ) == ["urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13"]


@pytest.mark.epubcheck
def test_legacy_empty_title_and_inline_svg(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    data = XHTML.replace(b"<title>Chapter</title>", b"<title></title>").replace(
        b"</body>",
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
        b'<title>Square</title><rect width="10" height="10"/></svg></body>',
    )
    legacy(source, xhtml=data)
    original = path_digest(source)
    result = execute(upgrade_request(source, output))
    assert result.validated and result.published and path_digest(source) == original
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read("OPS/chapter.xhtml"))
        assert root.xpath(
            "//*[local-name()='head']/*[local-name()='title']/text()"
        ) == ["Chapter"]
        package = etree.fromstring(archive.read("OPS/book.opf"))
        assert package.xpath("//*[local-name()='item'][@id='chapter']/@properties") == [
            "svg"
        ]
        assert root.xpath("//*[local-name()='rect']/@width") == ["10"]


def test_ambiguous_legacy_title_requires_review(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(
        source,
        xhtml=XHTML.replace(b"<title>Chapter</title>", b"<title></title>"),
        ncx=NCX.replace(b"chapter.xhtml#section", b"chapter.xhtml"),
    )
    original = path_digest(source)
    with pytest.raises(EPUBError, match="unambiguous authored NCX label"):
        execute(upgrade_request(source, output))
    assert not output.exists() and path_digest(source) == original
