import subprocess
import sys

import pytest

from benchmarks.agent_ablation import members
from benchmarks.p2_regrade import (
    CREATION_TITLES,
    TASKS,
    check_revision,
    complete_pages,
    registered_assignments,
    verify_authorized_changes,
    verify_created_text,
    xml,
)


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
