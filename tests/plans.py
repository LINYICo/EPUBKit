from pathlib import Path

from epubkit.book.archive import path_digest
from epubkit.draft.contracts import DraftEdit, DraftOperation
from epubkit.models import EditRequest, Operation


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
