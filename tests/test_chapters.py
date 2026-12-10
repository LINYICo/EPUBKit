import json
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image

from epubkit.book.archive import path_digest, write_candidate
from epubkit.engine import query_book
from epubkit.models import (
    ChapterAdd,
    ChapterMerge,
    ChapterRemove,
    ChapterSplit,
    CreateChapter,
    CreateImage,
    CreateRequest,
    EditRequest,
    EPUBError,
    NodeMoveBetween,
    NavigationTreeEdit,
    PackageAttribute,
    ExportRequest,
    SpineItemEdit,
    TextLocation,
    TextRangeReplace,
    QueryRequest,
    ResourceRemove,
    ResourceRename,
)
from epubkit.publication.build import create
from epubkit.publication.export import export
from epubkit.tools.content.document import DocumentEdits, node_sha256
from epubkit.tools.resources.references import independent_attribute_selector
from epubkit.tools.css.syntax import css
from epubkit.tools.resources.references import ReferenceScan
from epubkit.transaction import execute

FIRST = "EPUB/text/first.xhtml"
SECOND = "EPUB/text/second.xhtml"
THIRD = "EPUB/text/third.xhtml"
IMAGE = "EPUB/images/art.png"


def publication(tmp_path: Path, linked: bool = False, unused: bool = False) -> Path:
    first = tmp_path / "first.xhtml"
    first.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
        "<head><title>First</title></head><body><p>First</p>"
        '<p><img src="../images/art.png" alt="Art"/></p>'
        + ('<p><a href="second.xhtml">Second</a></p>' if linked else "")
        + "</body></html>",
        encoding="utf-8",
    )
    second = tmp_path / "second.xhtml"
    second.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
        "<head><title>Second</title></head><body><p>Second</p>"
        '<p><img src="../images/art.png" alt="Art"/></p></body></html>',
        encoding="utf-8",
    )
    image = tmp_path / "art.png"
    with Image.new("RGB", (20, 20), "blue") as picture:
        picture.save(image)
    images = [
        CreateImage(source=str(image), sha256=path_digest(image), filename=image.name)
    ]
    if unused:
        images.append(
            CreateImage(
                source=str(image), sha256=path_digest(image), filename="unused.png"
            )
        )
    output = tmp_path / "book.epub"
    create(
        CreateRequest(
            operation="publication.create",
            output=str(output),
            title="Book",
            language="en",
            chapters=[
                CreateChapter(
                    title=label,
                    source=str(path),
                    sha256=path_digest(path),
                    format="xhtml",
                    filename=path.name,
                )
                for label, path in [("First", first), ("Second", second)]
            ],
            images=images,
        )
    )
    return output


def insertion(book: Path, tmp_path: Path) -> EditRequest:
    source = tmp_path / "third.txt"
    source.write_text("New text 猫", encoding="utf-8")
    return EditRequest(
        source=str(book),
        output=str(tmp_path / "inserted.epub"),
        source_sha256=path_digest(book),
        operations=[
            ChapterAdd(
                operation="chapter.add",
                resource=THIRD,
                id="chapter-new",
                title="Third",
                language="en",
                source=str(source),
                sha256=path_digest(source),
                format="txt",
                expected_order=["chapter-1", "chapter-2"],
                position=1,
            )
        ],
    )


def removal(book: Path, output: Path, order: list[str]) -> EditRequest:
    inventory = query_book(
        QueryRequest(
            source=str(book),
            kind="resources",
            resource=SECOND,
            include_digest=True,
        )
    )
    digest = inventory.resources[0].sha256
    assert digest is not None
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=[
            ChapterRemove(
                operation="chapter.remove",
                resource=SECOND,
                expected_sha256=digest,
                expected_order=order,
                expected_label="Second",
            )
        ],
    )


def assert_structure(book: Path, resources: list[str], labels: list[str]) -> None:
    spine = query_book(QueryRequest(source=str(book), kind="spine")).spine
    nav = query_book(QueryRequest(source=str(book), kind="navigation")).navigation
    assert [entry.resource for entry in spine] == resources
    assert [entry.label for entry in nav] == labels


def assert_roundtrip(tmp_path: Path) -> None:
    book = publication(tmp_path)
    before = path_digest(book)
    plan = insertion(book, tmp_path)
    added = execute(plan)
    assert added.validated
    inserted = Path(added.path)
    assert_structure(inserted, [FIRST, THIRD, SECOND], ["First", "Third", "Second"])
    inserted_digest = path_digest(inserted)
    removed = execute(
        removal(
            inserted,
            tmp_path / "removed.epub",
            ["chapter-1", "chapter-new", "chapter-2"],
        )
    )
    assert removed.validated
    result = Path(removed.path)
    assert_structure(result, [FIRST, THIRD], ["First", "Third"])
    assert path_digest(book) == before
    assert path_digest(inserted) == inserted_digest
    with ZipFile(book) as original, ZipFile(result) as changed:
        assert SECOND not in changed.namelist()
        assert changed.read(FIRST) == original.read(FIRST)
        assert changed.read(IMAGE) == original.read(IMAGE)
        assert "New text 猫" in changed.read(THIRD).decode()


def test_roundtrip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_roundtrip(tmp_path)


@pytest.mark.epubcheck
def test_roundtrip_with_epubcheck(tmp_path: Path) -> None:
    assert_roundtrip(tmp_path)


def test_incoming_link_blocks_removal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path, linked=True)
    output = tmp_path / "removed.epub"
    with pytest.raises(EPUBError, match="additional incoming references"):
        execute(removal(book, output, ["chapter-1", "chapter-2"]))
    assert not output.exists()


def test_stale_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    request = insertion(book, tmp_path)
    request.operations[0] = request.operations[0].model_copy(
        update={"expected_order": ["chapter-2", "chapter-1"]}
    )
    with pytest.raises(EPUBError, match="Spine order"):
        execute(request)
    assert not Path(request.output).exists()


def test_new_chapter_missing_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    request = insertion(book, tmp_path)
    source = tmp_path / "broken.xhtml"
    source.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>X</title></head>'
        '<body><p><a href="missing.xhtml">Missing</a></p></body></html>'
    )
    request.operations[0] = request.operations[0].model_copy(
        update={
            "source": str(source),
            "sha256": path_digest(source),
            "format": "xhtml",
        }
    )
    with pytest.raises(EPUBError, match="complete static reference coverage"):
        execute(request)
    assert not Path(request.output).exists()


def test_changed_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    request = insertion(book, tmp_path)

    def validate(candidate: Path) -> tuple[bool, dict[str, object]]:
        (tmp_path / "third.txt").write_text("Changed")
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validate)
    with pytest.raises(EPUBError, match="Chapter input changed"):
        execute(request)
    assert not Path(request.output).exists()


def test_chapter_collision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    request = insertion(book, tmp_path)
    request.operations[0] = request.operations[0].model_copy(update={"resource": FIRST})
    with pytest.raises(EPUBError, match="Destination conflicts"):
        execute(request)
    assert not Path(request.output).exists()


def resource_digest(book: Path, resource: str) -> str:
    result = query_book(
        QueryRequest(
            source=str(book),
            kind="resources",
            resource=resource,
            include_digest=True,
        )
    )
    digest = result.resources[0].sha256
    assert digest is not None
    return digest


def split_plan(book: Path, output: Path, boundary: int = 1) -> EditRequest:
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=[
            ChapterSplit(
                operation="chapter.split",
                resource=FIRST,
                expected_sha256=resource_digest(book, FIRST),
                expected_order=["chapter-1", "chapter-2"],
                boundary=boundary,
                destination=THIRD,
                id="chapter-new",
                title="Split",
            )
        ],
    )


def assert_split_merge(tmp_path: Path) -> None:
    book = publication(tmp_path)
    original = path_digest(book)
    split = Path(execute(split_plan(book, tmp_path / "split.epub")).path)
    assert_structure(split, [FIRST, THIRD, SECOND], ["First", "Split", "Second"])
    merged = Path(
        execute(
            EditRequest(
                source=str(split),
                output=str(tmp_path / "merged.epub"),
                source_sha256=path_digest(split),
                operations=[
                    ChapterMerge(
                        operation="chapter.merge",
                        resource=FIRST,
                        expected_sha256=resource_digest(split, FIRST),
                        following=THIRD,
                        following_sha256=resource_digest(split, THIRD),
                        expected_order=["chapter-1", "chapter-new", "chapter-2"],
                    )
                ],
            )
        ).path
    )
    assert_structure(merged, [FIRST, SECOND], ["First", "Second"])
    assert path_digest(book) == original
    with ZipFile(book) as before, ZipFile(split) as middle, ZipFile(merged) as after:
        assert b"<p>First</p>" in middle.read(FIRST)
        assert b"../images/art.png" not in middle.read(FIRST)
        assert b"../images/art.png" in middle.read(THIRD)
        assert THIRD not in after.namelist()
        assert b"<p>First</p>" in after.read(FIRST)
        assert b"../images/art.png" in after.read(FIRST)
        assert before.read(SECOND) == after.read(SECOND)
        assert before.read(IMAGE) == after.read(IMAGE)


def test_split_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_split_merge(tmp_path)


@pytest.mark.epubcheck
def test_split_merge_with_epubcheck(tmp_path: Path) -> None:
    assert_split_merge(tmp_path)


def test_split_invalid_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    output = tmp_path / "split.epub"
    with pytest.raises(EPUBError, match="Split boundary"):
        execute(split_plan(book, output, boundary=2))
    assert not output.exists()


def test_split_rejects_direct_body_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    source = tmp_path / "mixed-body.epub"
    with ZipFile(book) as archive:
        first = archive.read(FIRST).replace(b"<body>", b"<body>Direct text")
        write_candidate(archive, source, {FIRST: first})
    original = path_digest(source)
    output = tmp_path / "split.epub"
    with pytest.raises(EPUBError, match="block-only body"):
        execute(split_plan(source, output))
    assert not output.exists() and path_digest(source) == original


@pytest.mark.parametrize("kind", ["remove", "split", "merge"])
def test_chapter_manifest_semantics_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    source = tmp_path / "manifest-semantics.epub"
    with ZipFile(book) as archive:
        opf = archive.read("EPUB/book.opf").replace(
            b'id="chapter-2"', b'id="chapter-2" properties="mathml"'
        )
        write_candidate(archive, source, {"EPUB/book.opf": opf})
    original = path_digest(source)
    output = tmp_path / "rejected.epub"
    if kind == "remove":
        request = removal(source, output, ["chapter-1", "chapter-2"])
    elif kind == "split":
        request = split_plan(source, output)
        request.operations[0] = request.operations[0].model_copy(
            update={
                "resource": SECOND,
                "expected_sha256": resource_digest(source, SECOND),
            }
        )
    else:
        request = EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                ChapterMerge(
                    operation="chapter.merge",
                    resource=FIRST,
                    expected_sha256=resource_digest(source, FIRST),
                    following=SECOND,
                    following_sha256=resource_digest(source, SECOND),
                    expected_order=["chapter-1", "chapter-2"],
                )
            ],
        )
    with pytest.raises(EPUBError, match="additional manifest semantics"):
        execute(request)
    assert not output.exists() and path_digest(source) == original


def test_linked_chapter_merge_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path, linked=True)
    output = tmp_path / "merged.epub"
    with pytest.raises(EPUBError, match="additional incoming references"):
        execute(
            EditRequest(
                source=str(book),
                output=str(output),
                source_sha256=path_digest(book),
                operations=[
                    ChapterMerge(
                        operation="chapter.merge",
                        resource=FIRST,
                        expected_sha256=resource_digest(book, FIRST),
                        following=SECOND,
                        following_sha256=resource_digest(book, SECOND),
                        expected_order=["chapter-1", "chapter-2"],
                    )
                ],
            )
        )
    assert not output.exists()


def assert_unused_removal(tmp_path: Path) -> None:
    book = publication(tmp_path, unused=True)
    original = path_digest(book)
    result = query_book(
        QueryRequest(source=str(book), kind="unused", include_digest=True)
    )
    assert not result.issues and len(result.resources) == 1
    candidate = result.resources[0]
    assert (
        candidate.resource == "EPUB/images/unused.png" and candidate.sha256 is not None
    )
    output = tmp_path / "cleaned.epub"
    execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=original,
            operations=[
                ResourceRemove(
                    operation="resource.remove_unused",
                    resource=candidate.resource,
                    expected_sha256=candidate.sha256,
                )
            ],
        )
    )
    assert path_digest(book) == original
    with ZipFile(book) as before, ZipFile(output) as after:
        assert candidate.resource not in after.namelist()
        for resource in [FIRST, SECOND, IMAGE]:
            assert before.read(resource) == after.read(resource)
    assert not query_book(QueryRequest(source=str(output), kind="unused")).resources


def test_unused_removal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    assert_unused_removal(tmp_path)


@pytest.mark.epubcheck
def test_unused_removal_with_epubcheck(tmp_path: Path) -> None:
    assert_unused_removal(tmp_path)


def test_used_image_removal_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    output = tmp_path / "cleaned.epub"
    with pytest.raises(EPUBError, match="eligible unused raster image"):
        execute(
            EditRequest(
                source=str(book),
                output=str(output),
                source_sha256=path_digest(book),
                operations=[
                    ResourceRemove(
                        operation="resource.remove_unused",
                        resource=IMAGE,
                        expected_sha256=resource_digest(book, IMAGE),
                    )
                ],
            )
        )
    assert not output.exists()


def test_merge_scans_source_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    scans = []
    original = ReferenceScan.run

    def counted(scan: ReferenceScan) -> None:
        scans.append(scan.request)
        original(scan)

    monkeypatch.setattr(ReferenceScan, "run", counted)
    execute(
        EditRequest(
            source=str(book),
            output=str(tmp_path / "merged.epub"),
            source_sha256=path_digest(book),
            operations=[
                ChapterMerge(
                    operation="chapter.merge",
                    resource=FIRST,
                    expected_sha256=resource_digest(book, FIRST),
                    following=SECOND,
                    following_sha256=resource_digest(book, SECOND),
                    expected_order=["chapter-1", "chapter-2"],
                )
            ],
        )
    )
    assert scans == [None, None]


@pytest.mark.parametrize("destination", [THIRD, "EPUB/parts/deep/third.xhtml"])
@pytest.mark.epubcheck
def test_linked_nested_split_merge(tmp_path: Path, destination: str) -> None:
    book = publication(tmp_path)
    source = tmp_path / "linked.epub"
    with ZipFile(book) as archive:
        nav = next(name for name in archive.namelist() if name.endswith("/nav.xhtml"))
        first = archive.read(FIRST).replace(
            b"<p>First</p>",
            b'<p id="start">First <a href="#art">Art</a></p>',
        )
        first = first.replace(
            b"<p><img",
            b'<p id="art" aria-describedby="caption"><a href="#start">Back</a>'
            b'<span id="caption">Caption</span><img',
        )
        second = archive.read(SECOND).replace(
            b"<p>Second</p>",
            b'<p>Second <a href="first.xhtml#art">Art</a></p>',
        )
        navigation = archive.read(nav).replace(
            b">First</a></li>",
            b'>First</a><ol><li><a href="text/first.xhtml#art">Art</a></li></ol></li>',
        )
        write_candidate(
            archive, source, {FIRST: first, SECOND: second, nav: navigation}
        )
    original = path_digest(source)
    split = tmp_path / "linked-split.epub"
    request = split_plan(source, split)
    request.operations[0] = request.operations[0].model_copy(
        update={"migrate_references": True, "destination": destination}
    )
    result = execute(request)
    assert result.validated and path_digest(source) == original
    with ZipFile(split) as archive:
        outgoing = (
            b"third.xhtml" if destination == THIRD else b"../parts/deep/third.xhtml"
        )
        incoming = b"first.xhtml" if destination == THIRD else b"../../text/first.xhtml"
        image = (
            b"../images/art.png" if destination == THIRD else b"../../images/art.png"
        )
        assert b'href="' + outgoing + b'#art"' in archive.read(FIRST)
        assert b'href="' + incoming + b'#start"' in archive.read(destination)
        assert b'href="' + outgoing + b'#art"' in archive.read(SECOND)
        assert b"third.xhtml#art" in archive.read(nav)
        assert b'id="art"' in archive.read(destination)
        assert b'aria-describedby="caption"' in archive.read(destination)
        assert b'id="caption"' in archive.read(destination)
        assert image in archive.read(destination)
    merged = tmp_path / "linked-merged.epub"
    result = execute(
        EditRequest(
            source=str(split),
            output=str(merged),
            source_sha256=path_digest(split),
            operations=[
                ChapterMerge(
                    operation="chapter.merge",
                    resource=FIRST,
                    expected_sha256=resource_digest(split, FIRST),
                    following=destination,
                    following_sha256=resource_digest(split, destination),
                    expected_order=["chapter-1", "chapter-new", "chapter-2"],
                    migrate_references=True,
                )
            ],
        )
    )
    assert result.validated
    with ZipFile(merged) as archive:
        assert destination not in archive.namelist()
        assert b'id="art"' in archive.read(FIRST)
        assert b"../images/art.png" in archive.read(FIRST)
        assert b"first.xhtml#art" in archive.read(SECOND)
        assert b"first.xhtml#art" in archive.read(nav)
        assert b">Split</a>" in archive.read(nav)
        assert b">Art</a>" in archive.read(nav)
    assert path_digest(source) == original


def test_linked_merge_requires_boundary_id(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path, linked=True)
    output = tmp_path / "merged.epub"
    original = path_digest(book)
    with pytest.raises(EPUBError, match="existing ID"):
        execute(
            EditRequest(
                source=str(book),
                output=str(output),
                source_sha256=original,
                operations=[
                    ChapterMerge(
                        operation="chapter.merge",
                        resource=FIRST,
                        expected_sha256=resource_digest(book, FIRST),
                        following=SECOND,
                        following_sha256=resource_digest(book, SECOND),
                        expected_order=["chapter-1", "chapter-2"],
                        migrate_references=True,
                    )
                ],
            )
        )
    assert not output.exists() and path_digest(book) == original


def test_split_cross_boundary_idref_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = publication(tmp_path)
    source = tmp_path / "idref.epub"
    with ZipFile(book) as archive:
        data = (
            archive.read(FIRST)
            .replace(b"<p>First</p>", b'<p id="start">First</p>')
            .replace(b"<p><img", b'<p aria-describedby="start"><img')
        )
        write_candidate(archive, source, {FIRST: data})
    original = path_digest(source)
    output = tmp_path / "split.epub"
    request = split_plan(source, output)
    request.operations[0] = request.operations[0].model_copy(
        update={"migrate_references": True}
    )
    with pytest.raises(EPUBError) as error:
        execute(request)
    assert error.value.code == "INCOMPLETE_REFERENCES"
    assert not output.exists() and path_digest(source) == original


def node_move_fixture(tmp_path: Path, conflict: str = "") -> Path:
    book = publication(tmp_path)
    source = tmp_path / "linked-nodes.epub"
    with ZipFile(book) as archive:
        first = archive.read(FIRST).replace(
            b"<p>First</p>",
            b'<p id="start">First <a href="#art">Art</a></p>',
        )
        first = first.replace(
            b"<p><img",
            b'<p id="art" aria-describedby="caption" '
            b'style="background-image: url(../images/art.png)">'
            b'<a href="#start">Back</a><a href="#caption">Local</a>'
            b'<span id="caption">Caption</span><img',
        )
        second = archive.read(SECOND).replace(
            b"<p>Second</p>",
            b'<p>Second <a href="first.xhtml#art">Art</a></p>',
        )
        if conflict == "id":
            second = second.replace(b"<p>Second", b'<p id="art">Second')
        if conflict == "idref":
            first = first.replace(
                b'<p id="start">', b'<p id="start" aria-describedby="caption">'
            )
        nav = archive.read("EPUB/nav.xhtml").replace(
            b">First</a></li>",
            b'>First</a><ol><li><a href="text/first.xhtml#art">Art</a></li></ol></li>',
        )
        write_candidate(
            archive, source, {FIRST: first, SECOND: second, "EPUB/nav.xhtml": nav}
        )
    return source


def node_move_request(source: Path, output: Path, destination: str) -> EditRequest:
    def target(resource: str, path: list[int]) -> str:
        request = QueryRequest(
            source=str(source), kind="nodes", resource=resource, path=path
        )
        return query_book(request).nodes[0].sha256

    return EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source),
        operations=[
            NodeMoveBetween(
                operation="content.node_move_between",
                resource=FIRST,
                path=[2, 2],
                expected_sha256=target(FIRST, [2, 2]),
                destination=destination,
                parent_path=[2],
                parent_sha256=target(destination, [2]),
                position=1,
            )
        ],
    )


@pytest.mark.parametrize("cross_directory", [False, True])
@pytest.mark.epubcheck
def test_node_move_between(tmp_path: Path, cross_directory: bool) -> None:
    source = node_move_fixture(tmp_path)
    destination = SECOND
    if cross_directory:
        relocated = tmp_path / "relocated.epub"
        destination = "EPUB/parts/deep/second.xhtml"
        refs = query_book(
            QueryRequest(source=str(source), kind="references", resource=SECOND)
        )
        execute(
            EditRequest(
                source=str(source),
                output=str(relocated),
                source_sha256=path_digest(source),
                operations=[
                    ResourceRename(
                        operation="resource.rename",
                        resource=SECOND,
                        expected_sha256=resource_digest(source, SECOND),
                        destination=destination,
                        expected_references=len(refs.references),
                    )
                ],
            )
        )
        source = relocated
    original = path_digest(source)
    output = tmp_path / "moved.epub"
    result = execute(node_move_request(source, output, destination))
    assert result.validated and path_digest(source) == original
    with ZipFile(output) as archive:
        first = archive.read(FIRST)
        second = archive.read(destination)
        incoming = b"../parts/deep/second.xhtml" if cross_directory else b"second.xhtml"
        back = b"../../text/first.xhtml" if cross_directory else b"first.xhtml"
        asset = b"../../images/art.png" if cross_directory else b"../images/art.png"
        assert b'id="art"' not in first
        assert b'href="' + incoming + b'#art"' in first
        assert b'id="art"' in second
        assert b'href="' + back + b'#start"' in second
        assert b'href="#caption"' in second
        assert b'aria-describedby="caption"' in second
        assert b'src="' + asset + b'"' in second
        assert asset in second
        assert b"second.xhtml#art" in archive.read("EPUB/nav.xhtml")


def test_node_move_between_preserves_source_tail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = node_move_fixture(tmp_path)
    tailed = tmp_path / "tailed.epub"
    with ZipFile(source) as archive:
        first = archive.read(FIRST).replace(b"</body>", b"Outside tail</body>")
        write_candidate(archive, tailed, {FIRST: first})
    original = path_digest(tailed)
    output = tmp_path / "moved-tail.epub"
    assert execute(node_move_request(tailed, output, SECOND)).validated
    with ZipFile(output) as archive:
        assert b"Outside tail" in archive.read(FIRST)
        assert b"Outside tail" not in archive.read(SECOND)
    assert path_digest(tailed) == original


@pytest.mark.parametrize("conflict", ["id", "idref"])
def test_node_move_between_rejects_conflicts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, conflict: str
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = node_move_fixture(tmp_path, conflict)
    original = path_digest(source)
    output = tmp_path / "rejected.epub"
    with pytest.raises(EPUBError) as error:
        execute(node_move_request(source, output, SECOND))
    assert error.value.code == (
        "DUPLICATE_ID" if conflict == "id" else "INCOMPLETE_REFERENCES"
    )
    assert not output.exists() and path_digest(source) == original


@pytest.mark.parametrize("kind", ["split", "merge", "move"])
def test_structural_edit_rejects_uncertain_css_fragment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    book = node_move_fixture(tmp_path)
    source = tmp_path / "local-css-fragment.epub"
    with ZipFile(book) as archive:
        opf = archive.read("EPUB/book.opf").replace(
            b"</manifest>",
            (
                b'<item id="shared-style" href="shared.style" media-type="text/css"/>'
                b"</manifest>"
            ),
        )
        link = b'<link rel="stylesheet" href="../shared.style"/></head>'
        first = archive.read(FIRST).replace(b"</head>", link)
        second = archive.read(SECOND).replace(b"</head>", link)
        second = second.replace(b"<p>Second", b'<p id="section">Second')
        fragment = "section" if kind == "merge" else "art"
        write_candidate(
            archive,
            source,
            {"EPUB/book.opf": opf, FIRST: first, SECOND: second},
            additions={
                "EPUB/shared.style": f"p {{ filter: url(#{fragment}); }}".encode()
            },
        )
    original = path_digest(source)
    output = tmp_path / "rejected.epub"
    if kind == "split":
        request = split_plan(source, output)
        request.operations[0] = request.operations[0].model_copy(
            update={"migrate_references": True}
        )
    elif kind == "move":
        request = node_move_request(source, output, SECOND)
    else:
        request = EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=original,
            operations=[
                ChapterMerge(
                    operation="chapter.merge",
                    resource=FIRST,
                    expected_sha256=resource_digest(source, FIRST),
                    following=SECOND,
                    following_sha256=resource_digest(source, SECOND),
                    expected_order=["chapter-1", "chapter-2"],
                    migrate_references=True,
                )
            ],
        )
    with pytest.raises(EPUBError) as error:
        execute(request)
    assert error.value.code == "INCOMPLETE_REFERENCES"
    assert "External CSS fragment has uncertain document scope" in str(
        error.value.details
    )
    assert not output.exists() and path_digest(source) == original


@pytest.mark.epubcheck
def test_copy_between_preserves_incoming_references(tmp_path: Path) -> None:
    source = node_move_fixture(tmp_path)
    output = tmp_path / "copied.epub"
    request = node_move_request(source, output, SECOND)
    request.operations[0] = request.operations[0].model_copy(
        update={"operation": "content.node_copy_between"}
    )
    assert execute(request).validated
    with ZipFile(source) as original, ZipFile(output) as edited:
        assert edited.read(FIRST) == original.read(FIRST)
        assert edited.read("EPUB/nav.xhtml") == original.read("EPUB/nav.xhtml")
        second = edited.read(SECOND)
        assert b'id="art"' in second
        assert b'href="#caption"' in second
        assert b'href="first.xhtml#start"' in second
        assert b'href="first.xhtml#art"' in second
    assert path_digest(source) == request.source_sha256


def test_nested_range_preserves_block_structure() -> None:
    data = (
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>T</title></head>'
        b'<body><section><p>Alpha</p><div><p>Beta</p></div></section></body></html>'
    )
    edits = DocumentEdits({FIRST}, lambda resource: data)
    tree = edits.document(FIRST)
    container = tree.getroot()[1][0]
    result = edits.replace_range(
        TextRangeReplace(
            operation="content.replace_range",
            resource=FIRST,
            container_path=[2, 1],
            expected_sha256=node_sha256(container),
            start=TextLocation(resource=FIRST, path=[2, 1, 1], slot="text"),
            start_offset=0,
            end=TextLocation(resource=FIRST, path=[2, 1, 2, 1], slot="text"),
            end_offset=4,
            expected="Alpha\nBeta",
            value="Replacement",
            across_blocks=True,
            nested_blocks=True,
        )
    )
    assert result is not None
    assert container[0].text == "Replacement"
    assert not container[1][0].text
    assert len(container) == 2 and len(container[1]) == 1


def test_bundle_exports_native_members(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = publication(tmp_path)
    digest = path_digest(source)
    output = tmp_path / "bundle.zip"
    result = export(
        ExportRequest(
            operation="publication.export",
            source=str(source),
            source_sha256=digest,
            output=str(output),
            format="bundle",
        )
    )
    assert result.published and result.output_sha256 == path_digest(output)
    with ZipFile(source) as original, ZipFile(output) as bundle:
        for name in original.namelist():
            if not name.endswith("/"):
                assert bundle.read("publication/" + name) == original.read(name)
        assert json.loads(bundle.read("manifest.json"))["resources"]
    assert path_digest(source) == digest


def test_navigation_tree_and_package_primitives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = publication(tmp_path)
    before = path_digest(source)
    nav = query_book(QueryRequest(source=str(source), kind="navigation")).navigation
    assert nav[0].section_sha256 is not None
    output = tmp_path / "nav.epub"
    execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=before,
            operations=[
                NavigationTreeEdit(
                    operation="navigation.node_add",
                    resource=nav[0].resource,
                    expected_sha256=nav[0].section_sha256,
                    parent_path=nav[0].path,
                    position=0,
                    label="Extra",
                    href="text/second.xhtml",
                )
            ],
        )
    )
    rows = query_book(QueryRequest(source=str(output), kind="navigation")).navigation
    assert [(row.label, row.depth) for row in rows] == [
        ("First", 0),
        ("Extra", 1),
        ("Second", 0),
    ]
    assert rows[1].section_sha256 is not None
    moved = tmp_path / "moved-nav.epub"
    execute(
        EditRequest(
            source=str(output),
            output=str(moved),
            source_sha256=path_digest(output),
            operations=[
                NavigationTreeEdit(
                    operation="navigation.node_move",
                    resource=rows[1].resource,
                    expected_sha256=rows[1].section_sha256,
                    path=rows[1].path,
                    position=2,
                )
            ],
        )
    )
    rows = query_book(QueryRequest(source=str(moved), kind="navigation")).navigation
    assert [(row.label, row.depth) for row in rows] == [
        ("First", 0),
        ("Second", 0),
        ("Extra", 0),
    ]
    nodes = query_book(QueryRequest(source=str(source), kind="package")).nodes
    item = next(
        node
        for node in nodes
        if node.tag.endswith("}itemref")
        and node.markup
        and 'idref="chapter-2"' in node.markup
    )
    package_output = tmp_path / "package.epub"
    execute(
        EditRequest(
            source=str(source),
            output=str(package_output),
            source_sha256=before,
            operations=[
                PackageAttribute(
                    operation="package.attribute",
                    path=nodes[0].path,
                    expected_sha256=nodes[0].sha256,
                    name="dir",
                    expected=None,
                    value="ltr",
                ),
                SpineItemEdit(
                    operation="spine.item_remove",
                    expected_sha256=item.sha256,
                    idref="chapter-2",
                ),
            ],
        )
    )
    result = query_book(QueryRequest(source=str(package_output), kind="spine"))
    assert len(result.spine) == 1
    assert path_digest(source) == before


def test_reference_safe_attribute_selectors() -> None:
    tokens = css.parse_component_value_list('aria-label="note"')
    assert independent_attribute_selector(tokens)
    tokens = css.parse_component_value_list('xml|lang="en"')
    assert independent_attribute_selector(
        tokens, {"xml": "http://www.w3.org/XML/1998/namespace"}
    )
    assert not independent_attribute_selector(
        css.parse_component_value_list('aria-labelledby="anchor"')
    )
