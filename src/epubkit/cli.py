import json
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from typing import get_args
from zipfile import BadZipFile

import typer
lazy from pydantic import BaseModel, ValidationError

lazy from epubkit import draft, engine, preview
lazy from epubkit.book.archive import MAX_XML_BYTES, open_regular, read_bounded
lazy from epubkit.jsonio import load_json
lazy from epubkit.models import (
    CreateRequest,
    EditRequest,
    EPUBError,
    ExportRequest,
    PreviewAction,
    PreviewPrepare,
    PreviewRecover,
    QueryRequest,
)
lazy from epubkit.models.base import operation_tags
lazy from epubkit.models.query import BatchQuery
lazy from epubkit.models.results import PREVIEW_MODELS, PUBLICATION_MODELS
lazy from epubkit.publication.build import create
lazy from epubkit.publication.export import export
lazy from epubkit.runtime import doctor as detect
lazy from epubkit.transaction import execute as apply
lazy from epubkit.validation import validate as check

MISSING = sentinel("MISSING")
app = typer.Typer(no_args_is_help=True, add_completion=False)


def run(operation: Callable[[], object]) -> None:
    try:
        result = operation()
        typer.echo(
            result.model_dump_json()
            if isinstance(result, BaseModel)
            else json.dumps(result, ensure_ascii=False)
        )
    except (EPUBError, OSError, ValueError, KeyError, BadZipFile, ValidationError) as exc:
        code = exc.code if isinstance(exc, EPUBError) else "INVALID_INPUT"
        error = {
            "code": code,
            "message": "Request does not match schema"
            if isinstance(exc, ValidationError)
            else str(exc),
        }
        payload: dict[str, object] = {"error": error}
        if isinstance(exc, EPUBError) and exc.details is not None:
            payload["details"] = exc.details
        if isinstance(exc, ValidationError):
            issues = exc.errors(include_url=False, include_context=False, include_input=False)
            locations = [".".join(str(part) for part in issue["loc"])[:160] for issue in issues[:3]]
            if locations:
                error["message"] += ": " + "; ".join(locations)
            details: dict[str, object] = {"issues": issues[:20], "issue_count": exc.error_count()}
            for field, key in (
                ("operations", "operation_index"),
                ("queries", "query_index"),
                ("staged_queries", "query_index"),
            ):
                indices = {
                    following
                    for issue in issues
                    for name, following in pairwise(issue["loc"])
                    if name == field and isinstance(following, int)
                }
                if len(indices) == 1:
                    details[key] = next(iter(indices))
            payload["details"] = details
        if notes := getattr(exc, "__notes__", None):
            payload["notes"] = notes
        typer.echo(json.dumps(payload, ensure_ascii=False))
        raise typer.Exit(1) from exc


@app.command()
def doctor(smoke: bool = False) -> None:
    def check() -> dict[str, object]:
        report = detect(smoke)
        if not report["ready"]:
            raise EPUBError("ENV_NOT_READY", "Runtime prerequisites or smoke test failed", report)
        return report

    run(check)


@app.command()
def tools(schema: bool = False, category: str | None = None, operation: str | None = None) -> None:
    run(lambda: engine.tool_specs(schema, category, operation))


@app.command()
def inspect(
    source: Path, digest: bool = False, cover_digest: bool = False, repairable: bool = False
) -> None:
    run(lambda: engine.inspect_book(source, digest, cover_digest, repairable))


def read_request(path: Path) -> bytes:
    with open_regular(path) as stream:
        return read_bounded(stream, MAX_XML_BYTES, "Request")


def request_object(path: Path) -> dict[str, object]:
    payload = load_json(read_request(path))
    if not isinstance(payload, dict):
        raise EPUBError("INVALID_INPUT", "Expected a JSON request object")
    return payload


@app.command()
def query(request: Path, compact: bool = False) -> None:
    def dispatch() -> object:
        payload = request_object(request)
        operation = payload.get("operation", MISSING)
        if operation is MISSING:
            result = engine.query_book(QueryRequest.model_validate(payload))
            return result.compact_dump() if compact else result
        if operation == "query.batch":
            return engine.query_batch(BatchQuery.model_validate(payload), compact=compact)
        if operation == "draft.query":
            return draft.query_draft(draft.DraftQuery.model_validate(payload))
        raise ValueError("Unknown query operation")

    run(dispatch)


@app.command()
def execute(request: Path) -> None:
    def dispatch() -> object:
        payload = request_object(request)
        operation = payload.get("operation", MISSING)
        if operation is MISSING:
            return apply(EditRequest.model_validate(payload))
        if not isinstance(operation, str):
            raise EPUBError("INVALID_INPUT", "Request operation must be a string")
        is_draft = operation.startswith("draft.")
        contracts = (
            get_args(draft.DraftRequest) if is_draft else (*PUBLICATION_MODELS, *PREVIEW_MODELS)
        )
        contract = next((model for model in contracts if operation in operation_tags(model)), None)
        if contract is None:
            raise ValueError(f"Unknown execute operation: {operation}")
        submitted = contract.model_validate(payload)
        if is_draft and isinstance(submitted, draft.DraftRequest):
            return draft.execute_draft(submitted)
        if isinstance(submitted, ExportRequest):
            return export(submitted)
        if isinstance(submitted, PreviewRecover):
            return preview.recover(submitted)
        if isinstance(submitted, PreviewAction):
            return preview.action(submitted)
        if isinstance(submitted, CreateRequest):
            return create(submitted)
        if isinstance(submitted, PreviewPrepare):
            if isinstance(submitted.plan, EditRequest):
                return apply(submitted.plan, prepare=True, staged_queries=submitted.staged_queries)
            if submitted.staged_queries:
                raise EPUBError("INVALID_QUERY", "Staged queries require an edit plan")
            return create(submitted.plan, prepare=True)
        raise ValueError("Unknown publication plan")

    run(dispatch)


@app.command()
def validate(source: Path) -> None:
    def result() -> dict[str, object]:
        accepted, report = check(source)
        if not accepted:
            raise EPUBError("VALIDATION_FAILED", "Publication failed EPUBCheck", report)
        return {"accepted": accepted, "report": report}

    run(result)
