import json
from collections.abc import Callable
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
        error = {"code": code, "message": str(exc)}
        payload: dict[str, object] = {"error": error}
        if isinstance(exc, EPUBError) and exc.details is not None:
            payload["details"] = exc.details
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
def tools(schema: bool = False) -> None:
    from epubkit.engine import tool_specs

    run(lambda: tool_specs(schema))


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


@app.command()
def query(request: Path) -> None:
    from pydantic import TypeAdapter

    from epubkit.draft import DraftQuery, query_draft
    from epubkit.engine import query_book
    from epubkit.models import QueryRequest

    def dispatch() -> object:
        submitted = TypeAdapter(QueryRequest | DraftQuery).validate_json(
            read_request(request)
        )
        if isinstance(submitted, DraftQuery):
            return query_draft(submitted)
        return query_book(submitted)

    run(dispatch)


@app.command()
def execute(request: Path) -> None:
    from pydantic import TypeAdapter

    from epubkit.draft import (
        DraftBackup,
        DraftCreate,
        DraftEdit,
        DraftPublish,
        execute_draft,
    )
    from epubkit.models import (
        CreateRequest,
        EditRequest,
        ExportRequest,
        PreviewAction,
        PreviewPrepare,
        PreviewRecover,
    )
    from epubkit.transaction import execute as apply

    def dispatch() -> object:
        submitted = TypeAdapter(
            EditRequest
            | CreateRequest
            | ExportRequest
            | PreviewPrepare
            | PreviewAction
            | PreviewRecover
            | DraftCreate
            | DraftEdit
            | DraftPublish
            | DraftBackup
        ).validate_json(read_request(request))
        if isinstance(submitted, (DraftCreate, DraftEdit, DraftPublish, DraftBackup)):
            return execute_draft(submitted)
        if isinstance(submitted, ExportRequest):
            from epubkit.tools.export import export

            return export(submitted)
        if isinstance(submitted, PreviewRecover):
            from epubkit.preview import recover

            return recover(submitted)
        if isinstance(submitted, PreviewAction):
            from epubkit.preview import action

            return action(submitted)
        prepare = isinstance(submitted, PreviewPrepare)
        plan = submitted.plan if isinstance(submitted, PreviewPrepare) else submitted
        if isinstance(plan, CreateRequest):
            from epubkit.tools.publication import create

            return create(plan, prepare=prepare)
        return apply(plan, prepare=prepare)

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
