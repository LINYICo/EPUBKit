import sqlite3

from epubkit.book import package as opf
from epubkit.book.archive import MAX_XML_BYTES, read_input
from epubkit.draft import store
from epubkit.draft.contracts import (
    DRAFT_NATIVE_QUERY_KINDS,
    DraftAssetPut,
    DraftChapterPut,
    DraftOperation,
)
from epubkit.models import EPUBError, QueryRequest, TextLocation, TextReplace, edit
from epubkit.models.edit import DocumentOperation as NativeEdit
from epubkit.models.query import validate_query
from epubkit.publication.build import validate_asset
from epubkit.tools.content import document as xhtml
from epubkit.tools.content.editing import TextBindings, apply_document_edit
from epubkit.tools.content.importer import import_chapter
from epubkit.tools.css.styles import StylesheetData, query_embedded


def put_chapter(
    connection: sqlite3.Connection, book: sqlite3.Row, operation: DraftChapterPut
) -> None:
    chapter = operation.chapter
    if chapter.filename is None or not chapter.title.strip():
        raise EPUBError("INVALID_TARGET", "Chapter requires a filename and title")
    if (chapter.viewport is not None) != (book["layout"] == "pre-paginated"):
        raise EPUBError("INVALID_VIEWPORT", "Chapter viewport differs from draft layout")
    path = "EPUB/text/" + chapter.filename
    row = store.chapter_row(connection, operation.id)
    if (row is None) != (operation.expected_sha256 is None):
        raise EPUBError(
            "STALE_TARGET", "Chapter existence differs from expectation", store.chapter_details(row)
        )
    if row is not None and row["resource"] != path:
        raise EPUBError("INVALID_TARGET", "Chapter replacement must preserve its path")
    _, raw = read_input(chapter.source, chapter.sha256, MAX_XML_BYTES, "Chapter")
    data = import_chapter(chapter, raw, store.metadata_for(connection).language, normalize=True)
    store.put_resource(connection, path, "application/xhtml+xml", data, operation.expected_sha256)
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
    href, media = validate_asset(asset, data)
    store.put_resource(connection, "EPUB/" + href, media, data, operation.expected_sha256)


class DraftDocument(xhtml.DocumentEdits):
    def __init__(self, row: sqlite3.Row):
        if row["media_type"] != "application/xhtml+xml":
            raise EPUBError("INVALID_TARGET", "Expected a draft XHTML document")
        self.resource = row["path"]
        self.digest = row["sha256"]
        self.stored_size = len(row["data"])
        self.slot: TextLocation | None = None
        self.remaining = 0
        super().__init__({self.resource}, {self.resource: row["data"]}.pop)

    def check_growth(self, connection: sqlite3.Connection, operation: NativeEdit) -> None:
        if isinstance(operation, TextReplace) and self.slot == operation.target:
            self.remaining -= len("&amp;") * len(operation.value)
            if self.remaining >= 0:
                return
        self.slot = operation.target if isinstance(operation, TextReplace) else None
        size = len(opf.xml_bytes(self.trees[self.resource]))
        self.remaining = min(
            MAX_XML_BYTES - size, store.check_limits(connection, growth=size - self.stored_size)
        )


def reusable_resource(operation: DraftOperation | None) -> str | None:
    if isinstance(operation, TextReplace):
        return operation.target.resource
    if isinstance(operation, (edit.AttributeEdit, edit.InlineDeclarationEdit)):
        return operation.resource
    return None


def edit_native(
    connection: sqlite3.Connection,
    operation: NativeEdit,
    staged: TextBindings | None = None,
    index: int = 0,
    previous: DraftDocument | None = None,
    following: DraftOperation | None = None,
) -> DraftDocument | None:
    resource = (
        operation.target.resource if isinstance(operation, TextReplace) else operation.resource
    )
    edits = previous
    if edits is None:
        row = store.resource_for(connection, resource)
        if isinstance(operation, edit.RuleListEdit) and operation.path is None:
            if row["media_type"] != "text/css":
                raise EPUBError("INVALID_TARGET", "Expected a draft stylesheet")
            digest = row["sha256"]
            sheet = StylesheetData(resource, row["data"])
            del row
            sheet.edit(operation)
            if sheet.output is not None:
                store.update_resource(connection, resource, sheet.output, expected=digest)
            return None
        edits = DraftDocument(row)
        del row
    change = apply_document_edit(edits, operation, staged, index)
    if reusable_resource(following) == resource == reusable_resource(operation):
        if change is not None:
            edits.check_growth(connection, operation)
        return edits
    for path, data in edits.drain():
        store.update_resource(connection, path, data, expected=edits.digest)
    return None


def query_native(connection: sqlite3.Connection, request: QueryRequest) -> dict[str, object]:
    validate_query(request)
    if request.resource is None or request.kind not in DRAFT_NATIVE_QUERY_KINDS:
        raise EPUBError("INVALID_QUERY", "Native draft query requires a supported resource")
    row = store.resource_for(connection, request.resource)
    if row["media_type"] == "application/xhtml+xml":
        tree = xhtml.parse_document(row["data"])
        del row
        if request.kind == "content":
            result = xhtml.query_document_matches([(request.resource, tree)], request)
        elif request.kind == "nodes":
            result = xhtml.query_document_nodes(tree, request)
        elif request.kind == "rules" and request.path is not None:
            result = query_embedded(tree, request)
        else:
            raise EPUBError("INVALID_QUERY", "Unsupported XHTML draft query")
    elif row["media_type"] == "text/css":
        if request.kind not in ("rules", "style_inventory") or request.path is not None:
            raise EPUBError("INVALID_QUERY", "Unsupported CSS draft query")
        sheet = StylesheetData(request.resource, row["data"])
        del row
        result = sheet.query(request)
    else:
        raise EPUBError("INVALID_TARGET", "Expected a textual draft resource")
    return result.compact_dump()
