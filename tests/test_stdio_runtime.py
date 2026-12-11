import io
import json
from pathlib import Path

import pytest

from benchmarks.agent_ablation import members, write_book
from benchmarks.stdio_runtime import serve
from epubkit.book.archive import path_digest
from epubkit.engine import query_book
from epubkit.models import QueryRequest


def request(identity: str, payload: dict, command: str = "query") -> dict:
    return {"id": identity, "command": command, "request": payload}


def run(workspace: Path, frames: list[dict]) -> list[dict]:
    source = io.BytesIO(
        b"".join(json.dumps(frame).encode() + b"\n" for frame in frames)
    )
    sink = io.BytesIO()
    serve(workspace, source, sink)
    return [json.loads(line) for line in sink.getvalue().splitlines()]


def test_full_query_result_and_workspace_separation(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    write_book(first / "book.epub", members())
    changed = members()
    name = "EPUB/book.opf"
    changed[name] = changed[name].replace(b"Sample book", b"Other book")
    write_book(second / "book.epub", changed)
    payload = {"source": "book.epub", "kind": "spine", "include_digest": True}
    frame = request("read", payload)
    for workspace in (first, second):
        expected = query_book(
            QueryRequest.model_validate(
                {**payload, "source": str(workspace / "book.epub")}
            )
        ).model_dump(mode="json")
        result = run(workspace, [frame, frame])
        assert result == [
            {"id": "read", "exit_code": 0, "result": expected},
            {"id": "read", "exit_code": 0, "result": expected},
        ]
    assert run(first, [frame]) != run(second, [frame])


def test_protocol_failure_does_not_poison_next_request(tmp_path: Path) -> None:
    write_book(tmp_path / "book.epub", members())
    source = tmp_path / "book.epub"
    before = path_digest(source)
    frames = [
        request("escape", {"source": "../book.epub", "kind": "spine"}),
        request("missing", {"source": "missing.epub", "kind": "spine"}),
        request("good", {"source": "book.epub", "kind": "spine"}),
    ]
    result = run(tmp_path, frames)
    assert [row["exit_code"] for row in result] == [2, 1, 0]
    assert result[0]["result"]["error"]["code"] == "INVALID_FRAME"
    assert path_digest(source) == before


@pytest.mark.epubcheck
def test_metadata_write_and_conflict_keep_original(tmp_path: Path) -> None:
    source = tmp_path / "book.epub"
    write_book(source, members())
    before = path_digest(source)
    plan = {
        "source": "book.epub",
        "output": "result.epub",
        "source_sha256": before,
        "operations": [
            {
                "operation": "metadata.replace",
                "field": "title",
                "expected": "Sample book",
                "value": "Reviewed book",
            }
        ],
    }
    frames = [
        request("edit", plan, "execute"),
        request("conflict", plan, "execute"),
        request("read", {"source": "result.epub", "kind": "metadata"}),
    ]
    first, conflict, read = run(tmp_path, frames)
    assert first["exit_code"] == 0 and first["result"]["published"] is True
    assert conflict["exit_code"] == 1
    assert read["exit_code"] == 0
    assert "Reviewed book" in json.dumps(read["result"])
    assert path_digest(source) == before
