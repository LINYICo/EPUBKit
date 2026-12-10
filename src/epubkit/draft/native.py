import sqlite3
from pathlib import Path

from epubkit.book.archive import MAX_XML_BYTES, read_input
from epubkit.book.package import xml_bytes
from epubkit.draft.contracts import DraftAssetPut, DraftChapterPut
from epubkit.draft.store import metadata_for, put_resource, resource_for
from epubkit.models import (
    AttributeEdit,
    CreateFont,
    CreateImage,
    DeclarationEdit,
    EPUBError,
    InlineDeclarationEdit,
    NodeEdit,
    NodeTransfer,
    QueryRequest,
    RuleEdit,
    StyleReplace,
    TextLocation,
    TextRangeReplace,
    TextReplace,
)
from epubkit.models.query import validate_query
from epubkit.publication.build import (
    IMAGE_TYPES,
    add_viewport,
    import_chapter,
    validate_stylesheet,
)
from epubkit.tools.content.document import (
    DocumentEdits,
    node_sha256,
    parse_document,
    query_document_matches,
    query_document_nodes,
)
from epubkit.tools.css.styles import (
    StylesheetData,
    css,
    edit_embedded,
    edit_inline,
    embedded_node,
    query_rule_rows,
)
from epubkit.tools.resources.images import verify_image


def put_chapter(
    connection: sqlite3.Connection, book: sqlite3.Row, operation: DraftChapterPut
) -> None:
    chapter = operation.chapter
    if chapter.filename is None or not chapter.title.strip():
        raise EPUBError("INVALID_TARGET", "Chapter requires a filename and title")
    if (chapter.viewport is not None) != (book["layout"] == "pre-paginated"):
        raise EPUBError(
            "INVALID_VIEWPORT", "Chapter viewport differs from draft layout"
        )
    path = "EPUB/text/" + chapter.filename
    row = connection.execute(
        "SELECT resource FROM chapters WHERE id=?", (operation.id,)
    ).fetchone()
    if (row is None) != (operation.expected_sha256 is None):
        raise EPUBError("STALE_TARGET", "Chapter existence differs from expectation")
    if row is not None and row["resource"] != path:
        raise EPUBError("INVALID_TARGET", "Chapter replacement must preserve its path")
    _, raw = read_input(chapter.source, chapter.sha256, MAX_XML_BYTES, "Chapter")
    data = xml_bytes(
        parse_document(import_chapter(chapter, raw, metadata_for(connection).language))
    )
    if chapter.viewport is not None:
        data = add_viewport(data, chapter.viewport)
    put_resource(
        connection, path, "application/xhtml+xml", data, operation.expected_sha256
    )
    viewport = chapter.viewport.model_dump_json() if chapter.viewport else None
    if row is None:
        position = connection.execute(
            "SELECT coalesce(max(position), -1) + 1 FROM chapters"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO chapters VALUES (?, ?, ?, ?, ?, ?)",
            (operation.id, path, chapter.title, position, chapter.nav_depth, viewport),
        )
    else:
        connection.execute(
            "UPDATE chapters SET title=?, nav_depth=?, viewport=? WHERE id=?",
            (chapter.title, chapter.nav_depth, viewport, operation.id),
        )


def put_asset(connection: sqlite3.Connection, operation: DraftAssetPut) -> None:
    asset = operation.asset
    _, data = read_input(asset.source, asset.sha256, MAX_XML_BYTES, "Draft asset")
    if isinstance(asset, CreateImage):
        media = IMAGE_TYPES[Path(asset.filename).suffix]
        verify_image(data, media)
        path = "EPUB/images/" + asset.filename
    elif isinstance(asset, CreateFont):
        from epubkit.tools.fonts.core import FONT_FORMAT_MEDIA, verify_embedding_font

        format = Path(asset.filename).suffix[1:]
        verify_embedding_font(data, format)
        media = FONT_FORMAT_MEDIA[format]
        path = "EPUB/fonts/" + asset.filename
    else:
        media = "text/css"
        validate_stylesheet(data)
        path = "EPUB/styles/" + asset.filename
    put_resource(connection, path, media, data, operation.expected_sha256)


NativeEdit = (
    TextReplace
    | TextRangeReplace
    | NodeEdit
    | NodeTransfer
    | AttributeEdit
    | StyleReplace
    | RuleEdit
    | DeclarationEdit
    | InlineDeclarationEdit
)


def edit_native(
    connection: sqlite3.Connection,
    operation: NativeEdit,
    staged: dict[int, tuple[TextLocation, str]] | None = None,
    index: int = 0,
) -> None:
    resource = (
        operation.target.resource
        if isinstance(operation, TextReplace)
        else operation.resource
    )
    row = resource_for(connection, resource)
    if isinstance(operation, (StyleReplace, RuleEdit, DeclarationEdit)) and (
        isinstance(operation, StyleReplace) or operation.path is None
    ):
        if row["media_type"] != "text/css":
            raise EPUBError("INVALID_TARGET", "Expected a draft stylesheet")
        sheet = StylesheetData(resource, row["data"])
        change = (
            sheet.replace(operation)
            if isinstance(operation, StyleReplace)
            else sheet.edit(operation)
        )
        if change is not None:
            put_resource(
                connection, resource, "text/css", sheet.serialize(), row["sha256"]
            )
        return
    if row["media_type"] != "application/xhtml+xml":
        raise EPUBError("INVALID_TARGET", "Expected a draft XHTML document")
    edits = DocumentEdits({resource}, lambda _: row["data"])
    if isinstance(operation, TextReplace):
        edits.replace(operation, staged, index)
    elif isinstance(operation, TextRangeReplace):
        edits.replace_range(operation)
    elif isinstance(operation, NodeEdit):
        edits.edit_node(operation)
    elif isinstance(operation, NodeTransfer):
        edits.transfer(operation)
    elif isinstance(operation, AttributeEdit):
        edits.edit_attribute(operation)
    elif isinstance(operation, InlineDeclarationEdit):
        edit_inline(edits, operation)
    elif isinstance(operation, (RuleEdit, DeclarationEdit)):
        edit_embedded(edits, operation)
    overlay: dict[str, bytes] = {}
    edits.flush(overlay)
    if resource in overlay:
        put_resource(
            connection, resource, row["media_type"], overlay[resource], row["sha256"]
        )


def query_native(
    connection: sqlite3.Connection, request: QueryRequest
) -> dict[str, object]:
    validate_query(request)
    if request.resource is None or request.kind not in {
        "content",
        "nodes",
        "rules",
        "styles",
    }:
        raise EPUBError(
            "INVALID_QUERY", "Native draft query requires a supported resource"
        )
    row = resource_for(connection, request.resource)
    if row["media_type"] == "application/xhtml+xml":
        tree = parse_document(row["data"])
        if request.kind == "content":
            result = query_document_matches([(request.resource, tree)], request)
        elif request.kind == "nodes":
            result = query_document_nodes(tree, request)
        elif request.kind == "rules" and request.path is not None:
            node = embedded_node(tree, request.path)
            result = query_rule_rows(
                css.parse_stylesheet(node.text or ""), node_sha256(node), request
            )
        else:
            raise EPUBError("INVALID_QUERY", "Unsupported XHTML draft query")
    elif row["media_type"] == "text/css":
        sheet = StylesheetData(request.resource, row["data"])
        if request.kind == "rules" and request.path is None:
            result = query_rule_rows(sheet.rules, sheet.snapshot(), request)
        elif request.kind == "styles":
            rows = [
                item
                for item in sheet.rows()
                if request.selector is None or item.selector == request.selector
            ]
            end = request.offset + request.limit
            return {
                "styles": [item.model_dump() for item in rows[request.offset : end]],
                "next_offset": end if end < len(rows) else None,
            }
        else:
            raise EPUBError("INVALID_QUERY", "Unsupported CSS draft query")
    else:
        raise EPUBError("INVALID_TARGET", "Expected a textual draft resource")
    return result.model_dump(exclude_defaults=True)
