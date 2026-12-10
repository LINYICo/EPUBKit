from collections.abc import Iterable

from epubkit.models import (
    AttributeEdit,
    Change,
    Contract,
    DeclarationEdit,
    InlineDeclarationEdit,
    NodeEdit,
    NodeTransfer,
    RuleEdit,
    TextLocation,
    TextRangeReplace,
    TextReplace,
)
from epubkit.tools.content.document import DocumentEdits

DocumentOperation = (
    TextReplace
    | TextRangeReplace
    | NodeEdit
    | NodeTransfer
    | AttributeEdit
    | InlineDeclarationEdit
    | RuleEdit
    | DeclarationEdit
)
TextBindings = dict[int, tuple[TextLocation, str]]


def text_bindings(operations: Iterable[Contract]) -> TextBindings | None:
    return (
        {}
        if any(
            isinstance(item, TextReplace) and not isinstance(item.slot_sha256, str)
            for item in operations
        )
        else None
    )


def apply_document_edit(
    edits: DocumentEdits,
    operation: DocumentOperation,
    staged: TextBindings | None,
    index: int,
) -> Change | None:
    if isinstance(operation, TextReplace):
        return edits.replace(operation, staged, index)
    if isinstance(operation, TextRangeReplace):
        return edits.replace_range(operation)
    if isinstance(operation, NodeEdit):
        return edits.edit_node(operation)
    if isinstance(operation, NodeTransfer):
        return edits.transfer(operation)
    if isinstance(operation, AttributeEdit):
        return edits.edit_attribute(operation)
    if isinstance(operation, InlineDeclarationEdit):
        from epubkit.tools.css.styles import edit_inline

        return edit_inline(edits, operation)
    from epubkit.tools.css.styles import edit_embedded

    return edit_embedded(edits, operation)
