from collections.abc import Callable, Sequence
from typing import Literal

from epubkit import models
from epubkit.models import Change, Contract, EPUBError
from epubkit.models.base import ConditionalOperation
from epubkit.models.edit import DocumentOperation
from epubkit.models.query import operation_error
from epubkit.tools.content.document import DocumentEdits
lazy from epubkit.tools.css.styles import edit_embedded, edit_inline

TextBindings = dict[int, tuple[models.TextLocation, str]]


def run_batch[Op: Contract](
    operations: Sequence[Op],
    apply: Callable[[Op, int, TextBindings | None], None],
    *,
    draft_kind: Callable[[Op], Literal["chapters", "resources", "native"]] | None = None,
) -> None:
    staged: TextBindings | None = None
    if any(
        isinstance(op, models.TextReplace) and not isinstance(op.slot_sha256, str)
        for op in operations
    ):
        staged = {}
    for index, op in enumerate(operations):
        try:
            if isinstance(op, ConditionalOperation):
                op.check_fields()
            if staged is not None and not isinstance(op, models.TextReplace):
                staged.clear()
            apply(op, index, staged)
        except EPUBError as exc:
            operation_error(exc, index, op, draft=draft_kind(op) if draft_kind else None)
            raise


def apply_document_edit(
    edits: DocumentEdits, op: DocumentOperation, staged: TextBindings | None, index: int
) -> Change | None:
    if isinstance(op, models.TextReplace):
        return edits.replace(op, staged, index)
    if isinstance(op, models.TextRangeReplace):
        return edits.replace_range(op)
    if isinstance(op, models.NodeEdit):
        return edits.edit_node(op)
    if isinstance(op, models.NodeTransfer):
        return edits.transfer(op)
    if isinstance(op, models.AttributeEdit):
        return edits.edit_attribute(op)
    if isinstance(op, models.InlineDeclarationEdit):
        return edit_inline(edits, op)
    return edit_embedded(edits, op)
