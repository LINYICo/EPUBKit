import argparse
import json
import os
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

import typer

from epubkit import cli

MAX_FRAME = 1024**2
MAX_PREVIEWS = 128
QUERY_OPERATIONS = {None, "query.batch", "draft.query"}
PREVIEW_ACTIONS = {"transaction.commit", "transaction.abort", "transaction.prune"}


def local_file(value: object, suffixes: set[str]) -> None:
    if (
        not isinstance(value, str)
        or not value
        or "/" in value
        or "\\" in value
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError("Expected a workspace-local filename")
    path = Path(value)
    if path.name != value or path.suffix.lower() not in suffixes or path.is_symlink():
        raise ValueError("Expected a regular workspace-local EPUB or draft filename")
    if path.exists() and not path.is_file():
        raise ValueError("Expected a regular workspace file")


def check_edit(plan: dict) -> None:
    local_file(plan.get("source"), {".epub"})
    local_file(plan.get("output"), {".epub"})
    operations = plan.get("operations")
    if not isinstance(operations, list) or not operations:
        raise ValueError("Prototype requires explicit metadata replacements")
    if any(
        not isinstance(operation, dict)
        or operation.get("operation") != "metadata.replace"
        for operation in operations
    ):
        raise ValueError("Prototype writes are restricted to metadata.replace")


def validate_frame(frame: dict) -> tuple[str, dict, bool]:
    if not isinstance(frame, dict) or set(frame) - {
        "id",
        "command",
        "request",
        "compact",
    }:
        raise ValueError("Unexpected frame fields")
    identity = frame.get("id")
    command = frame.get("command")
    payload = frame.get("request")
    compact = frame.get("compact", False)
    if not isinstance(identity, str) or not 1 <= len(identity) <= 128:
        raise ValueError("Expected a bounded string request ID")
    if not isinstance(payload, dict) or type(compact) is not bool:
        raise ValueError("Expected an object request and boolean compact flag")
    operation = payload.get("operation")
    if operation is not None and not isinstance(operation, str):
        raise ValueError("Expected a string operation")
    if command == "query":
        if operation not in QUERY_OPERATIONS:
            raise ValueError("Unsupported query operation")
        local_file(payload.get("source"), {".epub", ".epubkit"})
        if operation == "draft.query" and payload.get("native") is not None:
            native = payload["native"]
            if not isinstance(native, dict):
                raise ValueError("Expected native query object")
            if native.get("source") != payload["source"]:
                raise ValueError("Native query must use the same draft")
    elif command == "execute" and not compact:
        if operation is None:
            check_edit(payload)
        elif operation == "transaction.prepare":
            plan = payload.get("plan")
            if not isinstance(plan, dict) or "operation" in plan:
                raise ValueError("Expected an edit plan")
            check_edit(plan)
        elif operation in PREVIEW_ACTIONS:
            local_file(payload.get("output"), {".epub"})
        else:
            raise ValueError("Unsupported prototype write operation")
    else:
        raise ValueError("Unsupported prototype command")
    return command, payload, compact


def invoke(
    frame: dict, request_file: Path, previews: dict[str, tuple[str, str]]
) -> dict:
    try:
        command, payload, compact = validate_frame(frame)
        operation = payload.get("operation")
        if operation in PREVIEW_ACTIONS:
            token = payload.get("token")
            if not isinstance(token, str) or previews.get(token) != (
                payload.get("output"),
                payload.get("manifest_sha256"),
            ):
                raise ValueError("Preview was not prepared and bound in this session")
        if operation == "transaction.prepare" and len(previews) >= MAX_PREVIEWS:
            raise ValueError("Prototype preview limit reached")
        encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(
            "utf-8"
        )
    except ValueError as exc:
        return {
            "id": frame.get("id") if isinstance(frame, dict) else None,
            "exit_code": 2,
            "result": {"error": {"code": "INVALID_FRAME", "message": str(exc)}},
        }
    request_file.write_bytes(encoded)
    stdout = StringIO()
    exit_code = 0
    with redirect_stdout(stdout):
        try:
            if command == "query":
                cli.query(request_file, compact=compact)
            else:
                cli.execute(request_file)
        except typer.Exit as exc:
            exit_code = exc.exit_code
    result = json.loads(stdout.getvalue())
    if exit_code == 0 and operation == "transaction.prepare" and result.get("preview"):
        preview = result["preview"]
        previews[preview["token"]] = (
            payload["plan"]["output"],
            preview["manifest_sha256"],
        )
    elif exit_code == 0 and operation in PREVIEW_ACTIONS:
        previews.pop(payload["token"])
    return {"id": frame["id"], "exit_code": exit_code, "result": result}


def unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def invalid_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON constant: {value}")


def serve(workspace: Path, source: BinaryIO, sink: BinaryIO) -> None:
    root = workspace.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Expected an existing workspace directory")
    previous = Path.cwd()
    os.chdir(root)
    try:
        with TemporaryDirectory(prefix="epubkit-stdio-") as directory:
            request_file = Path(directory) / "request.json"
            previews: dict[str, tuple[str, str]] = {}
            while raw := source.readline(MAX_FRAME + 1):
                if len(raw) > MAX_FRAME or not raw.endswith(b"\n"):
                    raise ValueError("Incomplete or oversized prototype frame")
                try:
                    frame = json.loads(
                        raw,
                        object_pairs_hook=unique_object,
                        parse_constant=invalid_constant,
                    )
                except ValueError, UnicodeError:
                    result = {
                        "id": None,
                        "exit_code": 2,
                        "result": {
                            "error": {
                                "code": "INVALID_FRAME",
                                "message": "Invalid JSON",
                            }
                        },
                    }
                else:
                    result = invoke(frame, request_file, previews)
                sink.write(
                    json.dumps(result, ensure_ascii=True).encode("utf-8") + b"\n"
                )
                sink.flush()
    finally:
        os.chdir(previous)


def main() -> None:
    import sys

    parser = argparse.ArgumentParser()
    parser.add_argument("workspace", type=Path)
    args = parser.parse_args()
    serve(args.workspace, sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    main()
