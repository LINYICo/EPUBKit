import pytest

from benchmarks.agent_ablation import members
from benchmarks.p2_regrade import (
    TASKS,
    check_revision,
    complete_pages,
    registered_assignments,
    verify_authorized_changes,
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
