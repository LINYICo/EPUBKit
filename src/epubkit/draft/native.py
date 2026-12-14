import sqlite3
from dataclasses import dataclass

from epubkit.book.archive import MAX_XML_BYTES, read_input
from epubkit.book.package import xml_bytes
from epubkit.draft import store
from epubkit.draft.contracts import (
    DRAFT_NATIVE_QUERY_KINDS,
    DraftAssetPut,
    DraftChapterPut,
    DraftOperation,
)
from epubkit.models import (
    DeclarationEdit,
    EPUBError,
    QueryRequest,
    RuleEdit,
    TextLocation,
    TextReplace,
)
from epubkit.models.edit import DocumentOperation as NativeEdit
from epubkit.models.query import validate_query
from epubkit.publication.build import validate_asset
from epubkit.tools.content import document as xhtml
from epubkit.tools.content.document import DocumentEdits
from epubkit.tools.content.editing import TextBindings, apply_document_edit
from epubkit.tools.content.importer import import_chapter
from epubkit.tools.css.styles import StylesheetData, inventory_page, query_embedded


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


@dataclass(slots=True)
class DraftTextEdits:
    digest: str
    document: DocumentEdits
    stored_size: int
    slot: TextLocation | None = None
    remaining: int = 0

    def check_growth(self, connection: sqlite3.Connection, operation: TextReplace) -> None:
        if self.slot == operation.target:
            self.remaining -= len("&amp;") * len(operation.value)
            if self.remaining >= 0:
                return
        size = len(xml_bytes(self.document.document(operation.target.resource)))
        self.slot = operation.target
        self.remaining = min(
            MAX_XML_BYTES - size, store.check_limits(connection, growth=size - self.stored_size)
        )


def edit_native(
    connection: sqlite3.Connection,
    operation: NativeEdit,
    staged: TextBindings | None = None,
    index: int = 0,
    previous: DraftTextEdits | None = None,
    following: DraftOperation | None = None,
) -> DraftTextEdits | None:
    text = isinstance(operation, TextReplace)
    resource = operation.target.resource if text else operation.resource
    if previous is not None:
        edits = previous
    else:
        row = store.resource_for(connection, resource)
        digest = row["sha256"]
        if isinstance(operation, (RuleEdit, DeclarationEdit)) and operation.path is None:
            if row["media_type"] != "text/css":
                raise EPUBError("INVALID_TARGET", "Expected a draft stylesheet")
            sheet = StylesheetData(resource, row["data"])
            del row
            if sheet.edit(operation) is not None:
                store.update_resource(connection, resource, sheet.serialize(), expected=digest)
            return None
        if row["media_type"] != "application/xhtml+xml":
            raise EPUBError("INVALID_TARGET", "Expected a draft XHTML document")
        edits = DraftTextEdits(
            digest, DocumentEdits({resource}, {resource: row["data"]}.pop), len(row["data"])
        )
        del row
    change = apply_document_edit(edits.document, operation, staged, index)
    if text and isinstance(following, TextReplace) and following.target.resource == resource:
        if change is not None:
            edits.check_growth(connection, operation)
        return edits
    if resource in edits.document.dirty:
        store.update_resource(
            connection,
            resource,
            xml_bytes(edits.document.document(resource)),
            expected=edits.digest,
        )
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
        sheet = StylesheetData(request.resource, row["data"])
        del row
        if request.kind == "rules" and request.path is None:
            result = sheet.query(request)
        elif request.kind == "style_inventory":
            issues: list[str] = []
            result = inventory_page(sheet.inventory(issues), issues, request)
        else:
            raise EPUBError("INVALID_QUERY", "Unsupported CSS draft query")
    else:
        raise EPUBError("INVALID_TARGET", "Expected a textual draft resource")
    return result.compact_dump()
