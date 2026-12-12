from collections.abc import Iterable

from epubkit import models
from epubkit.models import Change, Contract
from epubkit.models.base import ConditionalOperation
from epubkit.tools.content.document import DocumentEdits
lazy from epubkit.tools.css.styles import edit_embedded, edit_inline

DocumentOperation = (
    models.TextReplace
    | models.TextRangeReplace
    | models.NodeEdit
    | models.NodeTransfer
    | models.AttributeEdit
    | models.InlineDeclarationEdit
    | models.RuleEdit
    | models.DeclarationEdit
)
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
    edits: DocumentEdits, operation: DocumentOperation, staged: TextBindings | None, index: int
) -> Change | None:
    if isinstance(operation, models.TextReplace):
        return edits.replace(operation, staged, index)
    if isinstance(operation, models.TextRangeReplace):
        return edits.replace_range(operation)
    if isinstance(operation, models.NodeEdit):
        return edits.edit_node(operation)
    if isinstance(operation, models.NodeTransfer):
        return edits.transfer(operation)
    if isinstance(operation, models.AttributeEdit):
        return edits.edit_attribute(operation)
    if isinstance(operation, models.InlineDeclarationEdit):
        return edit_inline(edits, operation)
    return edit_embedded(edits, operation)
