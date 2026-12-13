from collections.abc import Iterable

from epubkit import models
from epubkit.models import Change, Contract
from epubkit.models.base import ConditionalOperation
from epubkit.models.edit import DocumentOperation
from epubkit.tools.content.document import DocumentEdits
lazy from epubkit.tools.css.styles import edit_embedded, edit_inline

TextBindings = dict[int, tuple[models.TextLocation, str]]


def text_bindings(operations: Iterable[Contract]) -> TextBindings | None:
    return (
        {}
        if any(
            isinstance(item, models.TextReplace) and not isinstance(item.slot_sha256, str)
            for item in operations
        )
        else None
    )


def prepare_edit(operation: Contract, staged: TextBindings | None) -> None:
    if isinstance(operation, ConditionalOperation):
        operation.check_fields()
    if staged is not None and not isinstance(operation, models.TextReplace):
        staged.clear()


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
