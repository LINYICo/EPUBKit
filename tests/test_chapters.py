from pathlib import Path
from shutil import which
from zipfile import ZipFile

import pytest
from PIL import Image

from epubkit.book.archive import path_digest
from epubkit.engine import query_book
from epubkit.models import (
    ChapterAdd,
    ChapterRemove,
    CreateChapter,
    CreateImage,
    CreateRequest,
    EditRequest,
    EPUBError,
    QueryRequest,
)
from epubkit.tools.publication import create
from epubkit.transaction import execute

FIRST = "EPUB/text/first.xhtml"
SECOND = "EPUB/text/second.xhtml"
THIRD = "EPUB/text/third.xhtml"
IMAGE = "EPUB/images/art.png"


def publication(tmp_path: Path, linked: bool = False) -> Path:
    first = tmp_path / "first.xhtml"
    first.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
        '<head><title>First</title></head><body><p>First</p>'
        '<p><img src="../images/art.png" alt="Art"/></p>'
        + ('<p><a href="second.xhtml">Second</a></p>' if linked else "")
        + '</body></html>', encoding="utf-8",
    )
    second = tmp_path / "second.xhtml"
    second.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
        '<head><title>Second</title></head><body><p>Second</p>'
        '<p><img src="../images/art.png" alt="Art"/></p></body></html>', encoding="utf-8",
    )
    image = tmp_path / "art.png"
    with Image.new("RGB", (20, 20), "blue") as picture:
        picture.save(image)
    output = tmp_path / "book.epub"
    create(CreateRequest(
        operation="publication.create", output=str(output), title="Book", language="en",
        chapters=[
            CreateChapter(title=label, source=str(path), sha256=path_digest(path),
                          format="xhtml", filename=path.name)
            for label, path in [("First", first), ("Second", second)]
        ],
        images=[CreateImage(source=str(image), sha256=path_digest(image), filename=image.name)],
    ))
    return output


def insertion(book: Path, tmp_path: Path) -> EditRequest:
    source = tmp_path / "third.txt"
    source.write_text("New text 猫", encoding="utf-8")
    return EditRequest(
        source=str(book), output=str(tmp_path / "inserted.epub"), source_sha256=path_digest(book),
        operations=[ChapterAdd(
            operation="chapter.add", resource=THIRD, id="chapter-new", title="Third",
            language="en", source=str(source), sha256=path_digest(source), format="txt",
            expected_order=["chapter-1", "chapter-2"], position=1,
        )],
    )


def removal(book: Path, output: Path, order: list[str]) -> EditRequest:
    inventory = query_book(QueryRequest(
        source=str(book), kind="resources", resource=SECOND, include_digest=True,
    ))
    digest = inventory.resources[0].sha256
    assert digest is not None
    return EditRequest(
        source=str(book), output=str(output), source_sha256=path_digest(book),
        operations=[ChapterRemove(
            operation="chapter.remove", resource=SECOND, expected_sha256=digest,
            expected_order=order, expected_label="Second",
        )],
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
    removed = execute(removal(
        inserted, tmp_path / "removed.epub", ["chapter-1", "chapter-new", "chapter-2"],
    ))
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
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    assert_roundtrip(tmp_path)


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_roundtrip_with_epubcheck(tmp_path: Path) -> None:
    assert_roundtrip(tmp_path)


def test_incoming_link_blocks_removal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    book = publication(tmp_path, linked=True)
    output = tmp_path / "removed.epub"
    with pytest.raises(EPUBError, match="additional incoming references"):
        execute(removal(book, output, ["chapter-1", "chapter-2"]))
    assert not output.exists()


def test_stale_order(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    book = publication(tmp_path)
    request = insertion(book, tmp_path)
    request.operations[0] = request.operations[0].model_copy(update={"expected_order": ["chapter-2", "chapter-1"]})
    with pytest.raises(EPUBError, match="Spine order"):
        execute(request)
    assert not Path(request.output).exists()


def test_new_chapter_missing_reference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    book = publication(tmp_path)
    request = insertion(book, tmp_path)
    source = tmp_path / "broken.xhtml"
    source.write_text('<html xmlns="http://www.w3.org/1999/xhtml"><head><title>X</title></head>'
                      '<body><p><a href="missing.xhtml">Missing</a></p></body></html>')
    request.operations[0] = request.operations[0].model_copy(update={
        "source": str(source), "sha256": path_digest(source), "format": "xhtml",
    })
    with pytest.raises(EPUBError, match="complete static reference coverage"):
        execute(request)
    assert not Path(request.output).exists()


def test_changed_input(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    book = publication(tmp_path)
    request = insertion(book, tmp_path)

    def validate(candidate: Path) -> tuple[bool, dict[str, object]]:
        (tmp_path / "third.txt").write_text("Changed")
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.transaction.validate", validate)
    with pytest.raises(EPUBError, match="Chapter input changed"):
        execute(request)
    assert not Path(request.output).exists()


def test_chapter_collision(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("epubkit.transaction.validate", lambda path: (True, {"messages": []}))
    book = publication(tmp_path)
    request = insertion(book, tmp_path)
    request.operations[0] = request.operations[0].model_copy(update={"resource": FIRST})
    with pytest.raises(EPUBError, match="Chapter path conflicts"):
        execute(request)
    assert not Path(request.output).exists()
