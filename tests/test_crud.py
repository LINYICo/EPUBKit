from base64 import b64decode
from pathlib import Path
from zipfile import ZIP_STORED, BadZipFile, ZipFile

import pytest
from PIL import Image

from epubkit.book.archive import check_archive, path_digest
from epubkit.book.package import Package, xml_bytes
from epubkit.engine import query_book
from epubkit.models import (
    AssetEdit,
    AttributeEdit,
    CoverSet,
    CreateChapter,
    CreateRequest,
    CreateStylesheet,
    DeclarationEdit,
    EditRequest,
    EPUBError,
    MetadataReplace,
    NodeEdit,
    NodeInfo,
    NodeTransfer,
    Operation,
    QueryRequest,
    ResourceRename,
    RuleEdit,
    TextReplace,
)
from epubkit.publication.build import create
from epubkit.transaction import execute

CHAPTER = "EPUB/text/chapter-0001.xhtml"
CSS = "EPUB/styles/main.css"
NS = "http://www.w3.org/1999/xhtml"


def publication(tmp_path: Path) -> Path:
    source = tmp_path / "chapter.xhtml"
    source.write_text(
        f'<html xmlns="{NS}" lang="en" xml:lang="en"><head><title>Chapter</title>'
        '<link rel="stylesheet" href="../styles/main.css"/></head>'
        '<body><div><p id="a">One</p>tail<p>Two</p></div></body></html>',
        encoding="utf-8",
    )
    sheet = tmp_path / "main.css"
    sheet.write_text("p { color: black; }", encoding="utf-8")
    book = tmp_path / "source.epub"
    create(
        CreateRequest(
            operation="publication.create",
            output=str(book),
            title="Book",
            language="en",
            chapters=[
                CreateChapter(
                    title="Chapter",
                    source=str(source),
                    sha256=path_digest(source),
                    format="xhtml",
                )
            ],
            stylesheets=[
                CreateStylesheet(
                    source=str(sheet), sha256=path_digest(sheet), filename=sheet.name
                )
            ],
        )
    )
    return book


def apply(book: Path, output: Path, operation: Operation) -> Path:
    result = execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=path_digest(book),
            operations=[operation],
        )
    )
    assert result.validated
    return Path(result.path)


def node(book: Path, path: list[int]) -> NodeInfo:
    return query_book(
        QueryRequest(
            source=str(book),
            kind="nodes",
            resource=CHAPTER,
            path=path,
        )
    ).nodes[0]


def snapshot(book: Path) -> str:
    result = query_book(QueryRequest(source=str(book), kind="rules", resource=CSS))
    assert result.stylesheet_sha256 is not None
    return result.stylesheet_sha256


def assert_crud(tmp_path: Path) -> None:
    book = publication(tmp_path)
    original = path_digest(book)
    body = node(book, [2, 1])
    added = apply(
        book,
        tmp_path / "added.epub",
        NodeEdit(
            operation="content.node_add",
            resource=CHAPTER,
            path=body.path,
            expected_sha256=body.sha256,
            position=2,
            markup=f'<p xmlns="{NS}">Three</p>',
        ),
    )
    assert node(added, [2, 1, 3]).markup is not None
    target = node(added, [2, 1, 1])
    replaced = apply(
        added,
        tmp_path / "replaced.epub",
        NodeEdit(
            operation="content.node_replace",
            resource=CHAPTER,
            path=target.path,
            expected_sha256=target.sha256,
            markup=f'<p xmlns="{NS}" id="a">New</p>',
        ),
    )
    target = node(replaced, [2, 1, 1])
    removed = apply(
        replaced,
        tmp_path / "removed.epub",
        NodeEdit(
            operation="content.node_remove",
            resource=CHAPTER,
            path=target.path,
            expected_sha256=target.sha256,
        ),
    )
    with ZipFile(removed) as archive:
        data = archive.read(CHAPTER)
        assert b"tail" in data and b"Three" in data and b">New<" not in data
    added_rule = apply(
        removed,
        tmp_path / "rule.epub",
        RuleEdit(
            operation="style.rule_add",
            resource=CSS,
            expected_sha256=snapshot(removed),
            index=1,
            css="h1 { margin: 0; }",
        ),
    )
    declared = apply(
        added_rule,
        tmp_path / "decl.epub",
        DeclarationEdit(
            operation="style.declaration_add",
            resource=CSS,
            expected_sha256=snapshot(added_rule),
            rule=0,
            index=0,
            css="font-size: 1em",
        ),
    )
    result = query_book(QueryRequest(source=str(declared), kind="styles", resource=CSS))
    inserted = next(row for row in result.styles if row.property == "font-size")
    removed_decl = apply(
        declared,
        tmp_path / "decl-removed.epub",
        DeclarationEdit(
            operation="style.declaration_remove",
            resource=CSS,
            expected_sha256=snapshot(declared),
            rule=inserted.rule,
            index=inserted.declaration,
        ),
    )
    rules = query_book(
        QueryRequest(source=str(removed_decl), kind="rules", resource=CSS)
    ).rules
    h1 = next(row for row in rules if row.css and "h1" in row.css)
    updated = apply(
        removed_decl,
        tmp_path / "rule-replaced.epub",
        RuleEdit(
            operation="style.rule_replace",
            resource=CSS,
            expected_sha256=snapshot(removed_decl),
            index=h1.index,
            css="h2 { margin: 0; }",
        ),
    )
    final = apply(
        updated,
        tmp_path / "rule-removed.epub",
        RuleEdit(
            operation="style.rule_remove",
            resource=CSS,
            expected_sha256=snapshot(updated),
            index=h1.index,
        ),
    )
    assert [
        row.property
        for row in query_book(
            QueryRequest(
                source=str(final),
                kind="styles",
                resource=CSS,
            )
        ).styles
    ] == ["color"]
    assert path_digest(book) == original


def test_crud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_crud(tmp_path)


@pytest.mark.epubcheck
def test_crud_with_epubcheck(tmp_path: Path) -> None:
    assert_crud(tmp_path)


@pytest.mark.parametrize("operation_kind", ["node", "metadata"])
def test_serialized_xml_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, operation_kind: str
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    original = path_digest(book)
    target = node(book, [2, 1])
    operation: Operation = (
        NodeEdit(
            operation="content.node_add",
            resource=CHAPTER,
            path=target.path,
            expected_sha256=target.sha256,
            position=2,
            markup=f'<p xmlns="{NS}">Three</p>',
        )
        if operation_kind == "node"
        else MetadataReplace(field="title", expected="Book", value="New title")
    )
    monkeypatch.setattr("epubkit.book.package.MAX_XML_BYTES", 128)
    output = tmp_path / "oversized.epub"
    with pytest.raises(EPUBError, match="XML exceeds byte limit") as error:
        apply(book, output, operation)
    assert error.value.code == "RESOURCE_LIMIT"
    assert not output.exists() and path_digest(book) == original


@pytest.mark.parametrize(
    ("markup", "code"),
    [
        (f'<script xmlns="{NS}">1</script>', "INVALID_NODE"),
        (f'<p xmlns="{NS}" id="a">Duplicate</p>', "DUPLICATE_ID"),
        (f'<p xmlns="{NS}" onclick="alert(1)">Unsafe</p>', "INVALID_NODE"),
    ],
)
def test_bad_fragment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, markup: str, code: str
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    body = node(book, [2])
    output = tmp_path / "invalid.epub"
    original = path_digest(book)
    with pytest.raises(EPUBError) as error:
        apply(
            book,
            output,
            NodeEdit(
                operation="content.node_add",
                resource=CHAPTER,
                path=body.path,
                expected_sha256=body.sha256,
                position=0,
                markup=markup,
            ),
        )
    assert error.value.code == code
    assert not output.exists() and path_digest(book) == original


def test_stale_node(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    output = tmp_path / "invalid.epub"
    with pytest.raises(EPUBError, match="digest differs"):
        apply(
            book,
            output,
            NodeEdit(
                operation="content.node_remove",
                resource=CHAPTER,
                path=[2, 1, 1],
                expected_sha256="0" * 64,
            ),
        )
    assert not output.exists()


def test_declaration_injection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    output = tmp_path / "invalid.epub"
    with pytest.raises(EPUBError, match="one declaration"):
        apply(
            book,
            output,
            DeclarationEdit(
                operation="style.declaration_add",
                resource=CSS,
                expected_sha256=snapshot(book),
                rule=0,
                index=0,
                css="color: red; display: none",
            ),
        )
    assert not output.exists()


def test_asset_crud(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    sheet = tmp_path / "extra.css"
    sheet.write_text("p { margin: 0; }")
    resource = "EPUB/styles/extra.css"
    added = apply(
        book,
        tmp_path / "added.epub",
        AssetEdit(
            operation="resource.add",
            resource=resource,
            id="extra",
            media_type="text/css",
            source=str(sheet),
            sha256=path_digest(sheet),
        ),
    )
    result = query_book(
        QueryRequest(
            source=str(added),
            kind="bytes",
            resource=resource,
            byte_limit=5,
            include_digest=True,
        )
    ).bytes
    assert result is not None and result.sha256 == path_digest(sheet)
    assert b64decode(result.data_base64) == sheet.read_bytes()[:5]
    assert result.next_byte_offset == 5
    before = path_digest(sheet)
    sheet.write_text("p { margin: 1em; }")
    replaced = apply(
        added,
        tmp_path / "replaced.epub",
        AssetEdit(
            operation="resource.replace",
            resource=resource,
            expected_sha256=before,
            source=str(sheet),
            sha256=path_digest(sheet),
        ),
    )
    removed = apply(
        replaced,
        tmp_path / "removed.epub",
        AssetEdit(
            operation="resource.remove",
            resource=resource,
            expected_sha256=path_digest(sheet),
        ),
    )
    with ZipFile(removed) as archive:
        assert resource not in archive.namelist()
    with pytest.raises(EPUBError, match="references"):
        apply(
            book,
            tmp_path / "invalid.epub",
            AssetEdit(
                operation="resource.remove",
                resource=CSS,
                expected_sha256=path_digest(tmp_path / "main.css"),
            ),
        )


def test_zip_member_collision(tmp_path: Path) -> None:
    path = tmp_path / "bad.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("file", b"file")
        archive.writestr("file/child", b"child")
    with (
        ZipFile(path) as archive,
        pytest.raises(EPUBError, match="directory member collision"),
    ):
        check_archive(archive)


def test_local_mimetype_extra(tmp_path: Path) -> None:
    path = tmp_path / "bad.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
    data = bytearray(path.read_bytes())
    data[28:30] = b"\x01\x00"
    path.write_bytes(data)
    with (
        ZipFile(path) as archive,
        pytest.raises((EPUBError, BadZipFile, ValueError, OSError)),
    ):
        check_archive(archive)


def test_asset_and_content_single_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    sheet = tmp_path / "extra.css"
    sheet.write_text("p { margin: 0; }")
    resource = "EPUB/styles/extra.css"
    target = node(book, [2, 1, 1])
    output = tmp_path / "batch.epub"
    operations: list[Operation] = [
        AssetEdit(
            operation="resource.add",
            resource=resource,
            id="extra",
            media_type="text/css",
            source=str(sheet),
            sha256=path_digest(sheet),
        ),
        NodeEdit(
            operation="content.node_replace",
            resource=CHAPTER,
            path=target.path,
            expected_sha256=target.sha256,
            markup=f'<p xmlns="{NS}">Changed</p>',
        ),
        AssetEdit(
            operation="resource.remove",
            resource=resource,
            expected_sha256=path_digest(sheet),
        ),
    ]
    calls = []

    def validator(path: Path) -> tuple[bool, dict[str, object]]:
        calls.append(path)
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validator)
    result = execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=path_digest(book),
            operations=operations,
        )
    )
    assert result.validated and len(calls) == 1
    with ZipFile(output) as archive:
        assert resource not in archive.namelist()
        assert b"Changed" in archive.read(CHAPTER)


def test_xpath_nodes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    result = query_book(
        QueryRequest(
            source=str(book),
            kind="nodes",
            resource=CHAPTER,
            xpath="//h:p[@id='a']",
        )
    )
    assert len(result.nodes) == 1
    assert result.nodes[0].path == [2, 1, 1]
    assert result.nodes[0].sha256 == node(book, [2, 1, 1]).sha256
    with pytest.raises(EPUBError, match="element nodes"):
        query_book(
            QueryRequest(
                source=str(book), kind="nodes", resource=CHAPTER, xpath="count(//h:p)"
            )
        )


def assert_staged_relocation(tmp_path: Path) -> None:
    book = publication(tmp_path)
    original = path_digest(book)
    image = tmp_path / "asset.png"
    with Image.new("RGB", (4, 4), "red") as bitmap:
        bitmap.save(image)
    checksum = path_digest(image)
    first = "EPUB/images/one.png"
    second = "EPUB/images/two.png"
    third = "EPUB/images/three.png"
    output = tmp_path / "batch.epub"
    operations: list[Operation] = [
        AssetEdit(
            operation="resource.add",
            resource=first,
            id="asset",
            media_type="image/png",
            source=str(image),
            sha256=checksum,
        ),
        ResourceRename(
            operation="resource.rename",
            resource=first,
            expected_sha256=checksum,
            destination=second,
            expected_references=1,
        ),
        ResourceRename(
            operation="resource.rename",
            resource=second,
            expected_sha256=checksum,
            destination=third,
            expected_references=1,
        ),
        AssetEdit(
            operation="resource.remove",
            resource=third,
            expected_sha256=checksum,
        ),
        AssetEdit(
            operation="resource.add",
            resource=first,
            id="asset",
            media_type="image/png",
            source=str(image),
            sha256=checksum,
        ),
    ]
    result = execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=original,
            operations=operations,
        )
    )
    assert result.validated and result.published
    assert path_digest(book) == original
    with ZipFile(book) as before, ZipFile(output) as after:
        assert first in after.namelist()
        assert second not in after.namelist()
        assert third not in after.namelist()
        assert after.read(first) == image.read_bytes()
        assert before.read(CHAPTER) == after.read(CHAPTER)
        assert before.read(CSS) == after.read(CSS)


def test_staged_relocation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_staged_relocation(tmp_path)


@pytest.mark.epubcheck
def test_staged_relocation_with_epubcheck(tmp_path: Path) -> None:
    assert_staged_relocation(tmp_path)


def test_staged_asset_failure_rolls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    original = path_digest(book)
    image = tmp_path / "asset.png"
    with Image.new("RGB", (4, 4), "red") as bitmap:
        bitmap.save(image)
    resource = "EPUB/images/asset.png"
    output = tmp_path / "failed.epub"
    with pytest.raises(EPUBError, match="digest differs"):
        execute(
            EditRequest(
                source=str(book),
                output=str(output),
                source_sha256=original,
                operations=[
                    AssetEdit(
                        operation="resource.add",
                        resource=resource,
                        id="asset",
                        media_type="image/png",
                        source=str(image),
                        sha256=path_digest(image),
                    ),
                    ResourceRename(
                        operation="resource.rename",
                        resource=resource,
                        expected_sha256="0" * 64,
                        destination="EPUB/images/renamed.png",
                        expected_references=1,
                    ),
                ],
            )
        )
    assert not output.exists()
    assert path_digest(book) == original


def test_nested_css_and_inline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    result = query_book(QueryRequest(source=str(book), kind="rules", resource=CSS))
    assert result.stylesheet_sha256 is not None
    book = apply(
        book,
        tmp_path / "group.epub",
        RuleEdit(
            operation="style.rule_add",
            resource=CSS,
            expected_sha256=result.stylesheet_sha256,
            index=len(result.rules),
            css="@media print { p { color: black; } }",
        ),
    )
    group = next(
        rule
        for rule in query_book(
            QueryRequest(source=str(book), kind="rules", resource=CSS)
        ).rules
        if rule.type == "at-rule"
    )
    result = query_book(
        QueryRequest(
            source=str(book), kind="rules", resource=CSS, rule_parent=[group.index]
        )
    )
    rule = next(row for row in result.rules if row.type == "qualified-rule")
    assert result.stylesheet_sha256 is not None
    book = apply(
        book,
        tmp_path / "nested.epub",
        DeclarationEdit(
            operation="style.declaration_replace",
            resource=CSS,
            parent_path=[group.index],
            expected_sha256=result.stylesheet_sha256,
            rule=rule.index,
            index=1,
            css="color: blue",
        ),
    )
    target = node(book, [2, 1, 1])
    book = apply(
        book,
        tmp_path / "inline.epub",
        AttributeEdit(
            operation="content.attribute",
            resource=CHAPTER,
            path=target.path,
            expected_sha256=target.sha256,
            name="style",
            expected=None,
            value="margin: 1em",
        ),
    )
    with ZipFile(book) as archive:
        assert b"color: blue" in archive.read(CSS)
        assert b'style="margin: 1em"' in archive.read(CHAPTER)


def test_node_transfer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    parent = node(book, [2, 1])
    target = node(book, [2, 1, 2])
    book = apply(
        book,
        tmp_path / "copied.epub",
        NodeTransfer(
            operation="content.node_copy",
            resource=CHAPTER,
            path=target.path,
            expected_sha256=target.sha256,
            parent_path=parent.path,
            parent_sha256=parent.sha256,
            position=2,
        ),
    )
    target = node(book, [2, 1, 1])
    parent = node(book, [2, 1])
    book = apply(
        book,
        tmp_path / "moved.epub",
        NodeTransfer(
            operation="content.node_move",
            resource=CHAPTER,
            path=target.path,
            expected_sha256=target.sha256,
            parent_path=parent.path,
            parent_sha256=parent.sha256,
            position=3,
        ),
    )
    with ZipFile(book) as archive:
        chapter = archive.read(CHAPTER)
        assert chapter.count(b"<p>Two</p>") == 2
        assert b'tail<p>Two</p><p>Two</p><p id="a">One</p>' in chapter


def test_cover_declaration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    image = tmp_path / "cover.png"
    with Image.new("RGB", (4, 4), "blue") as bitmap:
        bitmap.save(image)
    resource = "EPUB/images/cover.png"
    sha = path_digest(image)
    book = apply(
        book,
        tmp_path / "image.epub",
        AssetEdit(
            operation="resource.add",
            resource=resource,
            id="cover",
            media_type="image/png",
            source=str(image),
            sha256=sha,
        ),
    )
    book = apply(
        book,
        tmp_path / "covered.epub",
        CoverSet(
            operation="cover.set",
            expected_resource=None,
            resource=resource,
            expected_sha256=sha,
        ),
    )
    with ZipFile(book) as archive:
        assert b'properties="cover-image"' in archive.read("EPUB/book.opf")
    book = apply(
        book,
        tmp_path / "uncovered.epub",
        CoverSet(
            operation="cover.set",
            expected_resource=resource,
            resource=None,
        ),
    )
    with ZipFile(book) as archive:
        assert b"cover-image" not in archive.read("EPUB/book.opf")
        assert archive.read(resource) == image.read_bytes()


def test_head_and_navigation_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    head = query_book(
        QueryRequest(
            source=str(book),
            kind="nodes",
            resource=CHAPTER,
            node_scope="head",
            path=[1],
        )
    ).nodes[0]
    book = apply(
        book,
        tmp_path / "style.epub",
        NodeEdit(
            operation="content.node_add",
            scope="head",
            resource=CHAPTER,
            path=head.path,
            expected_sha256=head.sha256,
            position=head.children,
            markup=f'<style xmlns="{NS}">p {{ color: red; }}</style>',
        ),
    )
    style = query_book(
        QueryRequest(
            source=str(book),
            kind="nodes",
            resource=CHAPTER,
            node_scope="head",
            xpath="//h:style",
        )
    ).nodes[0]
    book = apply(
        book,
        tmp_path / "removed.epub",
        NodeEdit(
            operation="content.node_remove",
            scope="head",
            resource=CHAPTER,
            path=style.path,
            expected_sha256=style.sha256,
        ),
    )
    nav = query_book(QueryRequest(source=str(book), kind="navigation")).navigation[0]
    label = query_book(
        QueryRequest(
            source=str(book), kind="nodes", resource=nav.resource, path=nav.path
        )
    ).nodes[0]
    book = apply(
        book,
        tmp_path / "retarget.epub",
        AttributeEdit(
            operation="content.attribute",
            resource=nav.resource,
            path=label.path,
            expected_sha256=label.sha256,
            name="href",
            expected=nav.href,
            value="text/chapter-0001.xhtml#a",
        ),
    )
    with ZipFile(book) as archive:
        assert b"<style" not in archive.read(CHAPTER)
        assert b"chapter-0001.xhtml#a" in archive.read(nav.resource)


def test_combined_edit_matches_sequential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    original = path_digest(book)
    match = query_book(
        QueryRequest(source=str(book), resource=CHAPTER, text="One")
    ).matches[0]
    text = TextReplace(
        operation="content.replace_text",
        target=match.target,
        slot_sha256=match.slot_sha256,
        offset=match.offset,
        expected=match.expected,
        value="Changed",
    )
    edited = apply(book, tmp_path / "text.epub", text)
    target = node(edited, [2, 1, 1])
    markup = NodeEdit(
        operation="content.node_replace",
        resource=CHAPTER,
        path=target.path,
        expected_sha256=target.sha256,
        markup=f'<p xmlns="{NS}" id="a"><em>Changed</em></p>',
    )
    edited = apply(edited, tmp_path / "node.epub", markup)
    style = RuleEdit(
        operation="style.rule_replace",
        resource=CSS,
        expected_sha256=snapshot(edited),
        index=0,
        css="p { color: blue; }",
    )
    edited = apply(edited, tmp_path / "style.epub", style)
    resource = query_book(
        QueryRequest(
            source=str(edited), kind="resources", resource=CSS, include_digest=True
        )
    ).resources[0]
    references = query_book(
        QueryRequest(
            source=str(edited), kind="references", resource=CSS, count_only=True
        )
    )
    assert resource.sha256 is not None
    assert references.coverage_complete and references.total is not None
    rename = ResourceRename(
        operation="resource.rename",
        resource=CSS,
        expected_sha256=resource.sha256,
        destination="EPUB/styles/renamed.css",
        expected_references=references.total,
    )
    sequential = apply(edited, tmp_path / "sequential.epub", rename)
    combined = tmp_path / "combined.epub"
    result = execute(
        EditRequest(
            source=str(book),
            output=str(combined),
            source_sha256=original,
            operations=[text, markup, style, rename],
        )
    )
    assert result.validated and path_digest(book) == original
    with ZipFile(sequential) as left, ZipFile(combined) as right:
        left_package, right_package = Package(left), Package(right)
        assert left_package.path == right_package.path
        assert set(left.namelist()) == set(right.namelist())
        for name in left.namelist():
            if name != left_package.path:
                assert left.read(name) == right.read(name)
        for package in (left_package, right_package):
            for item in package.tree.xpath(
                "//*[local-name()='meta' and @property='dcterms:modified']"
            ):
                item.text = "2026-01-01T00:00:00Z"
        assert xml_bytes(left_package.tree) == xml_bytes(right_package.tree)


def test_asset_input_digest_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    before = path_digest(book)
    source = tmp_path / "replacement.css"
    source.write_text("p { color: red; }", encoding="utf-8")
    actual = path_digest(source)
    target_digest = (
        query_book(
            QueryRequest(
                source=str(book), kind="resources", resource=CSS, include_digest=True
            )
        )
        .resources[0]
        .sha256
    )
    output = tmp_path / "output.epub"
    request = EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=before,
        operations=[
            MetadataReplace(field="title", expected="Book", value="Changed"),
            AssetEdit(
                operation="resource.replace",
                resource=CSS,
                expected_sha256=target_digest,
                source=str(source),
                sha256="0" * 64,
            ),
        ],
    )
    with pytest.raises(EPUBError) as failure:
        execute(request)
    assert failure.value.code == "STALE_SOURCE"
    details = failure.value.details
    assert details is not None
    assert details["expected"] == "0" * 64
    assert details["actual"] == actual
    assert details["operation_index"] == 1
    assert details["target_expected"] == {"expected_sha256": target_digest}
    assert not output.exists()
    assert path_digest(book) == before and path_digest(source) == actual
