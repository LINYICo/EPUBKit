import json
from collections.abc import Callable
from itertools import pairwise
from pathlib import Path
from zipfile import BadZipFile

import typer

app = typer.Typer(no_args_is_help=True, add_completion=False)


def run(operation: Callable[[], object]) -> None:
    from pydantic import BaseModel, ValidationError

    from epubkit.models import EPUBError

    try:
        result = operation()
        typer.echo(
            result.model_dump_json()
            if isinstance(result, BaseModel)
            else json.dumps(result, ensure_ascii=False)
        )
    except (
        EPUBError,
        OSError,
        ValueError,
        KeyError,
        BadZipFile,
        ValidationError,
    ) as exc:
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
            issues = exc.errors(
                include_url=False, include_context=False, include_input=False
            )
            locations = [
                ".".join(str(part) for part in issue["loc"])[:160]
                for issue in issues[:3]
            ]
            if locations:
                error["message"] += ": " + "; ".join(locations)
            details: dict[str, object] = {
                "issues": issues[:20],
                "issue_count": exc.error_count(),
            }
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
    from epubkit.models import EPUBError
    from epubkit.runtime import doctor as detect

    def check() -> dict[str, object]:
        report = detect(smoke)
        if not report["ready"]:
            raise EPUBError(
                "ENV_NOT_READY", "Runtime prerequisites or smoke test failed", report
            )
        return report

    run(check)


@app.command()
def tools(
    schema: bool = False,
    category: str | None = None,
    operation: str | None = None,
) -> None:
    from epubkit.engine import tool_specs

    run(lambda: tool_specs(schema, category, operation))


@app.command()
def inspect(
    source: Path,
    digest: bool = False,
    cover_digest: bool = False,
    repairable: bool = False,
) -> None:
    from epubkit.engine import inspect_book

    run(lambda: inspect_book(source, digest, cover_digest, repairable))


def read_request(path: Path) -> bytes:
    from epubkit.book.archive import MAX_XML_BYTES, open_regular, read_bounded

    with open_regular(path) as stream:
        return read_bounded(stream, MAX_XML_BYTES, "Request")


def request_object(path: Path) -> dict[str, object]:
    from epubkit.jsonio import load_json
    from epubkit.models import EPUBError

    payload = load_json(read_request(path))
    if not isinstance(payload, dict):
        raise EPUBError("INVALID_INPUT", "Expected a JSON request object")
    return payload


@app.command()
def query(request: Path, compact: bool = False) -> None:
    def dispatch() -> object:
        payload = request_object(request)
        if "operation" not in payload:
            from epubkit.engine import query_book
            from epubkit.models import QueryRequest

            result = query_book(QueryRequest.model_validate(payload))
            return result.compact_dump() if compact else result
        if payload["operation"] == "query.batch":
            from epubkit.engine import query_batch
            from epubkit.models.query import BatchQuery

            return query_batch(BatchQuery.model_validate(payload), compact=compact)
        if payload["operation"] == "draft.query":
            from epubkit.draft import DraftQuery, query_draft

            return query_draft(DraftQuery.model_validate(payload))
        raise ValueError("Unknown query operation")

    run(dispatch)


@app.command()
def execute(request: Path) -> None:
    from epubkit.draft import (
        DraftBackup,
        DraftCreate,
        DraftEdit,
        DraftPublish,
        DraftRecover,
        DraftUndo,
        execute_draft,
    )
    from epubkit.models import (
        CreateRequest,
        EditRequest,
        EPUBError,
        ExportRequest,
        PreviewAction,
        PreviewPrepare,
        PreviewRecover,
    )
    from epubkit.models.base import operation_tags
    from epubkit.transaction import execute as apply

    def dispatch() -> object:
        payload = request_object(request)
        if "operation" not in payload:
            return apply(EditRequest.model_validate(payload))
        operation = payload["operation"]
        if not isinstance(operation, str):
            raise EPUBError("INVALID_INPUT", "Request operation must be a string")
        contracts = {
            tag: model
            for model in (
                CreateRequest,
                ExportRequest,
                PreviewPrepare,
                PreviewAction,
                PreviewRecover,
                DraftCreate,
                DraftEdit,
                DraftPublish,
                DraftBackup,
                DraftRecover,
                DraftUndo,
            )
            for tag in operation_tags(model)
        }
        contract = contracts.get(operation)
        if contract is None:
            raise ValueError(f"Unknown execute operation: {operation}")
        submitted = contract.model_validate(payload)
        if isinstance(
            submitted,
            (
                DraftCreate,
                DraftEdit,
                DraftPublish,
                DraftBackup,
                DraftRecover,
                DraftUndo,
            ),
        ):
            return execute_draft(submitted)
        if isinstance(submitted, ExportRequest):
            from epubkit.publication.export import export

            return export(submitted)
        if isinstance(submitted, PreviewRecover):
            from epubkit.preview import recover

            return recover(submitted)
        if isinstance(submitted, PreviewAction):
            from epubkit.preview import action

            return action(submitted)
        prepare = isinstance(submitted, PreviewPrepare)
        plan = submitted.plan if isinstance(submitted, PreviewPrepare) else submitted
        staged_queries = (
            submitted.staged_queries if isinstance(submitted, PreviewPrepare) else None
        )
        if isinstance(plan, CreateRequest):
            if staged_queries:
                raise EPUBError("INVALID_QUERY", "Staged queries require an edit plan")
            from epubkit.publication.build import create

            return create(plan, prepare=prepare)
        if isinstance(plan, EditRequest):
            return apply(plan, prepare=prepare, staged_queries=staged_queries)
        raise ValueError("Unknown publication plan")

    run(dispatch)


@app.command()
def validate(source: Path) -> None:
    from epubkit.models import EPUBError
    from epubkit.validation import validate as check

    def result() -> dict[str, object]:
        accepted, report = check(source)
        if not accepted:
            raise EPUBError("VALIDATION_FAILED", "Publication failed EPUBCheck", report)
        return {"accepted": accepted, "report": report}

    run(result)
