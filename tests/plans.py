from pathlib import Path

from epubkit.book.archive import path_digest
from epubkit.draft import DraftQuery, edit_draft, query_draft
from epubkit.draft.contracts import DraftEdit, DraftOperation, DraftQueryKind
from epubkit.engine import query_book
from epubkit.models import (
    EditRequest,
    EditResult,
    Operation,
    QueryRequest,
    QueryResult,
    TextMatch,
    TextReplace,
)
from epubkit.models.query import QueryKind
from epubkit.transaction import execute


def epub_plan(
    source: Path, output: Path, *operations: Operation, digest: str | None = None
) -> EditRequest:
    return EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source) if digest is None else digest,
        operations=list(operations),
    )


def draft_plan(source: Path, revision: int, *operations: DraftOperation) -> DraftEdit:
    return DraftEdit(
        operation="draft.edit",
        source=str(source),
        expected_revision=revision,
        operations=list(operations),
    )


def run_edits(
    source: Path, output: Path, *operations: Operation, digest: str | None = None
) -> EditResult:
    return execute(epub_plan(source, output, *operations, digest=digest))


def run_draft(source: Path, revision: int, *operations: DraftOperation) -> dict[str, object]:
    return edit_draft(draft_plan(source, revision, *operations))


def book_query(source: Path | str, kind: QueryKind = "content", **options: object) -> QueryResult:
    return query_book(QueryRequest.model_validate(dict(source=str(source), kind=kind, **options)))


def draft_query(
    source: Path, kind: DraftQueryKind = "summary", **options: object
) -> dict[str, object]:
    return query_draft(
        DraftQuery.model_validate(
            dict(operation="draft.query", source=str(source), kind=kind, **options)
        )
    )


def replace_match(match: TextMatch, value: str) -> TextReplace:
    return TextReplace(
        operation="content.replace_text",
        target=match.target,
        slot_sha256=match.slot_sha256,
        offset=match.offset,
        expected=match.expected,
        value=value,
    )


def resource_digest(book: Path, resource: str) -> str:
    result = book_query(book, "resources", resource=resource, include_digest=True)
    digest = result.resources[0].sha256
    assert digest is not None
    return digest
