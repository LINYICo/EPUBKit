import pytest

from benchmarks.p2_regrade import (
    TASKS,
    check_revision,
    complete_pages,
    registered_assignments,
)


def page(offset: int, size: int, next_offset: int | None) -> tuple[dict, dict]:
    return (
        {
            "tool": "query",
            "arguments": {
                "request": {
                    "source": "book.epub",
                    "kind": "resources",
                    "offset": offset,
                }
            },
        },
        {"resources": [{}] * size, "next_offset": next_offset},
    )


def test_pagination_requires_contiguous_coverage() -> None:
    first, second = page(0, 2, 2), page(2, 1, None)
    assert complete_pages([second, first], "resources", 3)
    assert not complete_pages([second], "resources", 3)
    assert not complete_pages([page(0, 1, None)], "resources", 3)
    assert not complete_pages([page(0, 2, 2), page(1, 2, None)], "resources", 3)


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
