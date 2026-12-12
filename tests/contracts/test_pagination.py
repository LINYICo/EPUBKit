from collections.abc import Iterator

import pytest

from epubkit.models.query import QueryOptions, page_items, page_slice


@pytest.mark.parametrize(
    ("size", "offset", "limit", "expected", "next_offset", "consumed"),
    [
        (0, 0, 2, [], None, 0),
        (2, 0, 2, [0, 2], None, 2),
        (8, 2, 3, [4, 6, 8], 5, 6),
        (3, 10**30, 2, [], None, 3),
    ],
)
def test_page_items(
    size: int,
    offset: int,
    limit: int,
    expected: list[int],
    next_offset: int | None,
    consumed: int,
) -> None:
    visited: list[int] = []
    projected: list[int] = []

    def items() -> Iterator[int]:
        for value in range(size):
            visited.append(value)
            yield value

    def project(value: int) -> int:
        projected.append(value)
        return value * 2

    rows, following = page_items(
        items(), QueryOptions(offset=offset, limit=limit), project
    )
    assert rows == expected
    assert following == next_offset
    assert len(visited) == consumed
    assert projected == [value // 2 for value in expected]


@pytest.mark.parametrize(
    ("offset", "limit", "expected", "next_offset"),
    [
        (0, 3, [0, 1, 2], 3),
        (3, 3, [3, 4], None),
        (10**30, 2, [], None),
    ],
)
def test_page_slice(
    offset: int, limit: int, expected: list[int], next_offset: int | None
) -> None:
    assert page_slice(list(range(5)), QueryOptions(offset=offset, limit=limit)) == (
        expected,
        next_offset,
    )
