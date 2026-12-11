import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.agent_ablation import members, write_book
from benchmarks.p2_regrade import (
    CREATION_TITLES,
    TASKS,
    check_revision,
    complete_pages,
    extra_checks,
    registered_assignments,
    verify_authorized_changes,
    verify_created_text,
    verify_split_documents,
    xml,
)
from epubkit.book.archive import path_digest
from epubkit.draft import (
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
from epubkit.models import CreateChapter, CreateRequest
from epubkit.publication.build import create


def page(offset: int, ids: list[str], next_offset: int | None) -> tuple[dict, dict]:
    return (
        {
            "tool": "query",
            "arguments": {
                "request": {
                    "source": "book.epub",
                    "kind": "resources",
                    "offset": offset,
                    "limit": len(ids),
                }
            },
        },
        {
            "resources": [{"id": identity} for identity in ids],
            "next_offset": next_offset,
        },
    )


def test_pagination_requires_contiguous_correct_rows() -> None:
    expected = [{"id": identity} for identity in ("a", "b", "c")]
    first, second = page(0, ["a", "b"], 2), page(2, ["c"], None)
    assert complete_pages([second, first], "resources", expected)
    assert not complete_pages([second], "resources", expected)
    assert not complete_pages([page(0, ["a"], None)], "resources", expected)
    assert not complete_pages(
        [page(0, ["a", "b"], 2), page(1, ["b", "c"], None)], "resources", expected
    )
    for rows in (["b", "a"], ["a", "a"], ["a", "wrong"]):
        assert not complete_pages([page(0, rows, 2), second], "resources", expected)
    first[1]["resources"] = [{}, {}]
    assert not complete_pages([first, second], "resources", expected)


def test_unauthorized_metadata_and_resource_mutation() -> None:
    original = members()
    output = dict(original)
    package = "EPUB/book.opf"
    output[package] = original[package].replace(b"Sample book", b"Preview reviewed")
    verify_authorized_changes("A12", original, output)
    output[package] = output[package].replace(b">en</", b">fr</")
    with pytest.raises(AssertionError, match="unauthorized package"):
        verify_authorized_changes("A12", original, output)
    output[package] = original[package].replace(b"Sample book", b"Preview reviewed")
    output["EPUB/styles/main.css"] += b"p { color: red; }"
    with pytest.raises(AssertionError, match="unauthorized resource"):
        verify_authorized_changes("A12", original, output)


def test_assignment_matrix_fails_closed() -> None:
    rows = [
        {"task": task, "replicate": replica, "id": f"{task}-{replica}"}
        for task in TASKS
        for replica in range(1, 4)
    ]
    assert registered_assignments({"cases": rows}, []) == rows
    with pytest.raises(ValueError):
        registered_assignments({"cases": []}, [])
    with pytest.raises(ValueError):
        registered_assignments({"cases": rows[:-1]}, [])
    with pytest.raises(ValueError):
        registered_assignments({"cases": rows}, [{"id": "unregistered"}])


def test_revision_requires_a_query_after_last_edit() -> None:
    def call(operation: str, result: dict, **extra: object) -> tuple[dict, dict]:
        return (
            {
                "arguments": {
                    "request": {
                        "operation": operation,
                        "source": "book.epubkit",
                        **extra,
                    }
                }
            },
            result,
        )

    query = call("draft.query", {"revision": 2})
    edit = call("draft.edit", {"revision": 3})
    publish = call(
        "draft.publish",
        {"published": True},
        expected_revision=2,
        output="result.epub",
    )
    assert check_revision([query, publish])
    assert not check_revision([query, edit, publish])
    assert not check_revision([query, publish], actual_revision=3)


def test_original_creation_task_titles() -> None:
    assert CREATION_TITLES == {"A09": "Local fixture", "A10": "Draft Local"}


@pytest.mark.parametrize(
    "body",
    [
        "<h1>Local chapter</h1><p>Known local fixture text.</p><p/>",
        "<h1>Local chapter</h1><p>Known local fixture text.</p>",
        "<p>Known local fixture text.</p>",
    ],
)
def test_creation_trailing_newline(body: str) -> None:
    document = xml(
        f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>'.encode()
    )
    verify_created_text(document, "Known local fixture text.\n")


@pytest.mark.parametrize(
    "body",
    [
        "<p>one</p><p>two</p>",
        "<p>one</p><p/><p>extra</p><p>two</p>",
        "<p>one</p><p/><p>two</p><p/><p/>",
        "<p>one</p><p/><p>two <a href='https://example.org'>link</a></p>",
    ],
)
def test_creation_rejects_changed_content(body: str) -> None:
    document = xml(
        f'<html xmlns="http://www.w3.org/1999/xhtml"><body>{body}</body></html>'.encode()
    )
    with pytest.raises(AssertionError):
        verify_created_text(document, "one\n\ntwo\n")


def test_css_color_only() -> None:
    source = members()
    css = "EPUB/styles/main.css"
    source[css] = b"/* preserve */ p { color: black; margin: 0; } h1 {color:red}"
    book = {**source, css: b"/* preserve */ p {color:#123456;margin:0} h1 {color:red}"}
    verify_authorized_changes("A05", source, book)
    for candidate in (
        b"/* preserve */ p {color:#123456;margin:1px} h1 {color:red}",
        b"/* preserve */ p {color:#123456;margin:0} h1 {color:blue}",
        b"/* preserve */ p {color:#123456;margin:0} h1 {color:red} a {color:red}",
        b"p {color:#123456;margin:0} h1 {color:red}",
        b"/* preserve */ p {color:#123456!important;margin:0} h1 {color:red}",
    ):
        with pytest.raises(AssertionError):
            verify_authorized_changes("A05", source, {**book, css: candidate})


@pytest.mark.parametrize(
    "module",
    [
        "p2_regrade",
        "migration_oracle",
        "sample_library",
        "distribution_samples",
    ],
)
def test_acceptance_modules_reject_optimized_python(module: str) -> None:
    result = subprocess.run(
        [sys.executable, "-O", "-c", f"import benchmarks.{module}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "Acceptance checks require Python without optimization" in result.stderr


@pytest.mark.epubcheck
@pytest.mark.parametrize("task", ["A09", "A10"])
def test_original_creation_fixture_with_real_publication(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, task: str
) -> None:
    monkeypatch.chdir(tmp_path)
    write_book(Path("book.epub"), members())
    text = Path("chapter.txt")
    text.write_bytes(b"Local chapter\nKnown local fixture text.\n")
    row = {
        "task": task,
        "files": {
            name: path_digest(Path(name)) for name in ("book.epub", "chapter.txt")
        },
    }
    title = "Local fixture" if task == "A09" else "Draft Local"
    chapter = CreateChapter(
        title="Local chapter",
        source=str(text),
        sha256=path_digest(text),
        format="txt",
        filename=None if task == "A09" else "chapter.xhtml",
    )
    calls = []
    if task == "A09":
        create(
            CreateRequest(
                operation="publication.create",
                title=title,
                language="en",
                output="result.epub",
                chapters=[chapter],
            )
        )
    else:
        create_draft(
            DraftCreate(
                operation="draft.create",
                output="book.epubkit",
                metadata=DraftMetadata(title=title, language="en"),
            )
        )
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source="book.epubkit",
                expected_revision=0,
                operations=[
                    DraftChapterPut(
                        operation="draft.chapter_put", id="chapter", chapter=chapter
                    )
                ],
            )
        )
        query = DraftQuery(operation="draft.query", source="book.epubkit")
        result = query_draft(query)
        revision = result["revision"]
        assert isinstance(revision, int)
        publish = DraftPublish(
            operation="draft.publish",
            source="book.epubkit",
            expected_revision=revision,
            output="result.epub",
        )
        publication = publish_draft(publish)
        calls = [
            ({"arguments": {"request": query.model_dump(mode="json")}}, result),
            (
                {"arguments": {"request": publish.model_dump(mode="json")}},
                publication.model_dump(mode="json"),
            ),
        ]
    extra_checks(row, tmp_path, calls, {})


def test_split_preserves_complete_documents_and_navigation() -> None:
    source = members()
    chapter = "EPUB/text/chapter.xhtml"
    second = "EPUB/text/part-two.xhtml"
    nav = "EPUB/nav.xhtml"
    book = dict(source)
    first, latter = source[chapter].split(b'<p id="second">', 1)
    book[chapter] = first + b"</body></html>"
    head = source[chapter].split(b"<body>", 1)[0]
    book[second] = (
        head.replace(b"<title>Chapter</title>", b"<title>Part two</title>")
        + b'<body><p id="second">'
        + latter
    )
    book[nav] = source[nav].replace(
        b"</ol>", b'<li><a href="text/part-two.xhtml">Part two</a></li></ol>'
    )
    verify_split_documents(source, book)
    for path, old, new in (
        (chapter, b"<body>", b'<body class="changed">'),
        (second, b"../styles/main.css", b"other.css"),
        (nav, b"<h1>Contents</h1>", b"<h1>Changed</h1>"),
    ):
        with pytest.raises(AssertionError):
            verify_split_documents(source, {**book, path: book[path].replace(old, new)})
