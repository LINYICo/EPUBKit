from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest

from epubkit.book.archive import path_digest
from epubkit.book.package import etree
from epubkit.engine import query_book
from epubkit.models import (
    EditRequest,
    EPUBError,
    NavigationEntry,
    NavigationRename,
    QueryRequest,
    SpineReorder,
    TextReplace,
)
from epubkit.transaction import execute

XHTML = "http://www.w3.org/1999/xhtml"
OPF = "http://www.idpf.org/2007/opf"
CONTAINER = (
    '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>'
)
CHAPTER = (
    '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Chapter</title></head>'
    "<body><p>Unchanged</p></body></html>"
)
NAV = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
    '<head><title>Contents</title></head><body><nav epub:type="toc"><ol>'
    '<li><a href="a.xhtml#start">First</a><ol><li><a href="a.xhtml#sub">Nested</a></li></ol></li>'
    '<li><a href="b.xhtml"><em>Second</em></a></li></ol></nav>'
    '<nav epub:type="landmarks"><ol><li><a href="a.xhtml">Landmark</a></li></ol></nav>'
    '<nav epub:type="page-list"><ol><li><a href="a.xhtml#start">1</a></li></ol></nav>'
    "</body></html>"
)
NCX = (
    '<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap>'
    '<navPoint id="one" playOrder="1"><navLabel><text>First</text></navLabel>'
    '<content src="a.xhtml#start"/>'
    '<navPoint id="nested" playOrder="2"><navLabel><text>Nested</text></navLabel>'
    '<content src="a.xhtml#sub"/></navPoint></navPoint>'
    '<navPoint id="two" playOrder="3"><navLabel><text>Second</text></navLabel>'
    '<content src="b.xhtml"/></navPoint></navMap></ncx>'
)


@pytest.fixture(params=["3.0"])
def book(request: pytest.FixtureRequest, tmp_path: Path) -> Path:
    version = request.param
    nav_item = (
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        if version == "3.0"
        else '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>'
    )
    modified = (
        '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
        if version == "3.0"
        else ""
    )
    toc = ' toc="ncx"' if version == "2.0" else ""
    package = (
        f'<package xmlns="{OPF}" xmlns:dc="http://purl.org/dc/elements/1.1/" version="{version}">'
        f"<metadata><dc:title>Book</dc:title><dc:language>en</dc:language>{modified}</metadata>"
        f'<manifest>{nav_item}<item id="a" href="a.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="b" href="b.xhtml" media-type="application/xhtml+xml"/></manifest>'
        f'<spine{toc}><itemref idref="a" id="ref-a"/><!--keep-->'
        '<itemref idref="b" linear="no"/></spine></package>'
    )
    path = tmp_path / "book.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", package)
        archive.writestr("OPS/a.xhtml", CHAPTER)
        archive.writestr("OPS/b.xhtml", CHAPTER)
        if version == "3.0":
            archive.writestr("OPS/nav.xhtml", NAV)
        else:
            archive.writestr("OPS/toc.ncx", NCX)
    return path


def rename(entry: NavigationEntry, value: str) -> NavigationRename:
    return NavigationRename(
        operation="navigation.rename",
        section=entry.section,
        resource=entry.resource,
        path=entry.path,
        expected_href=entry.href,
        expected=entry.label,
        value=value,
    )


def test_inventory_and_navigation(book: Path) -> None:
    source = str(book)
    manifest = query_book(QueryRequest(source=source, kind="resources", limit=2))
    assert len(manifest.resources) == 2
    assert manifest.next_offset == 2
    assert manifest.resources[0].resource is not None
    spine = query_book(QueryRequest(source=source, kind="spine", include_digest=True))
    assert spine.source_sha256 == path_digest(book)
    assert [(entry.idref, entry.linear) for entry in spine.spine] == [
        ("a", True),
        ("b", False),
    ]
    first = query_book(QueryRequest(source=source, kind="navigation", limit=2))
    assert [(entry.label, entry.depth) for entry in first.navigation] == [
        ("First", 0),
        ("Nested", 1),
    ]
    assert first.next_offset == 2
    assert first.navigation[0].href == "a.xhtml#start"
    last = query_book(QueryRequest(source=source, kind="navigation", offset=2))
    assert [entry.label for entry in last.navigation] == ["Second"]
    assert last.next_offset is None
    empty = query_book(QueryRequest(source=source, kind="navigation", offset=10))
    assert not empty.navigation and empty.next_offset is None


def test_edit_spine_and_navigation(
    book: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = str(book)
    before = path_digest(book)
    entries = query_book(QueryRequest(source=source, kind="navigation")).navigation
    output = tmp_path / "output.epub"
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    result = execute(
        EditRequest(
            source=source,
            output=str(output),
            source_sha256=before,
            operations=[
                SpineReorder(
                    operation="spine.reorder", expected=["a", "b"], order=["b", "a"]
                ),
                rename(entries[1], "New nested"),
            ],
        )
    )
    assert result.validated
    assert path_digest(book) == before
    spine = query_book(QueryRequest(source=str(output), kind="spine")).spine
    assert [(entry.idref, entry.linear) for entry in spine] == [
        ("b", False),
        ("a", True),
    ]
    changed = query_book(QueryRequest(source=str(output), kind="navigation")).navigation
    assert changed[1].label == "New nested"
    assert changed[1].href == entries[1].href
    with ZipFile(output) as archive:
        root = etree.fromstring(archive.read("OPS/book.opf"))
        spine_node = root.find(f"{{{OPF}}}spine")
        assert spine_node[1].text == "keep"
        assert spine_node[2].get("id") == "ref-a"
        assert archive.read("OPS/a.xhtml") == CHAPTER.encode()


def test_reject_stale_order(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="Spine order differs"):
        execute(
            EditRequest(
                source=str(book),
                output=str(output),
                source_sha256=path_digest(book),
                operations=[
                    SpineReorder(
                        operation="spine.reorder", expected=["b", "a"], order=["a", "b"]
                    )
                ],
            )
        )
    assert not output.exists()


def test_reject_invalid_permutation(book: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="exact permutation"):
        execute(
            EditRequest(
                source=str(book),
                output=str(output),
                source_sha256=path_digest(book),
                operations=[
                    SpineReorder(
                        operation="spine.reorder", expected=["a", "b"], order=["a", "a"]
                    )
                ],
            )
        )
    assert not output.exists()


def test_reject_stale_navigation(book: Path, tmp_path: Path) -> None:
    entry = query_book(QueryRequest(source=str(book), kind="navigation")).navigation[0]
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="href or label"):
        execute(
            EditRequest(
                source=str(book),
                output=str(output),
                source_sha256=path_digest(book),
                operations=[
                    rename(entry, "New").model_copy(
                        update={"expected_href": "wrong.xhtml"}
                    )
                ],
            )
        )
    assert not output.exists()


def test_shared_nav_and_content_tree(
    book: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entries = query_book(QueryRequest(source=str(book), kind="navigation")).navigation
    if entries[0].format != "nav":
        return
    output = tmp_path / "output.epub"
    match = query_book(
        QueryRequest(source=str(book), resource=entries[0].resource, text="Landmark")
    ).matches[0]
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=path_digest(book),
            operations=[
                rename(entries[0], "New first"),
                TextReplace(
                    operation="content.replace_text",
                    target=match.target,
                    slot_sha256=match.slot_sha256,
                    offset=match.offset,
                    expected=match.expected,
                    value="New landmark",
                ),
            ],
        )
    )
    with ZipFile(output) as archive:
        data = archive.read(entries[0].resource)
        assert b"New first" in data
        assert b"New landmark" in data
    assert not entries[2].editable
    with pytest.raises(EPUBError, match="Mixed markup"):
        execute(
            EditRequest(
                source=str(book),
                output=str(tmp_path / "invalid.epub"),
                source_sha256=path_digest(book),
                operations=[rename(entries[2], "Invalid")],
            )
        )


def test_navigation_sections(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    entries = query_book(
        QueryRequest(source=str(book), kind="navigation", navigation_section="all")
    ).navigation
    assert [entry.section for entry in entries] == [
        "toc",
        "toc",
        "toc",
        "landmarks",
        "page-list",
    ]
    output = tmp_path / "sections.epub"
    result = execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=path_digest(book),
            operations=[rename(entries[3], "Start"), rename(entries[4], "i")],
        )
    )
    assert result.validated
    for section, label in [("landmarks", "Start"), ("page-list", "i")]:
        request = QueryRequest.model_validate(
            {
                "source": str(output),
                "kind": "navigation",
                "navigation_section": section,
            }
        )
        rows = query_book(request).navigation
        assert len(rows) == 1 and rows[0].label == label
    assert (
        len(query_book(QueryRequest(source=str(output), kind="navigation")).navigation)
        == 3
    )
