import hashlib
import json
import os
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import uuid4
from zipfile import ZipFile

from pydantic import Field, TypeAdapter

from epubkit.book.archive import (
    MAX_XML_BYTES,
    MIMETYPE,
    ArchiveView,
    path_digest,
    read_input,
)
from epubkit.book.package import xml_bytes
from epubkit.models import (
    SHA256,
    AttributeEdit,
    Change,
    ChapterMerge,
    ChapterSplit,
    Contract,
    CreateChapter,
    CreateCover,
    CreateFont,
    CreateImage,
    CreateMetadata,
    CreateRequest,
    CreateStylesheet,
    DeclarationEdit,
    EditResult,
    EPUBError,
    InlineDeclarationEdit,
    NodeEdit,
    NodeMoveBetween,
    NodeTransfer,
    QueryRequest,
    RuleEdit,
    StyleReplace,
    TextRangeReplace,
    TextReplace,
    Viewport,
)
from epubkit.tools.content import (
    DocumentEdits,
    node_sha256,
    parse_document,
    query_document_matches,
    query_document_nodes,
)
from epubkit.tools.images import verify_image
from epubkit.tools.publication import (
    IMAGE_TYPES,
    add_viewport,
    build_publication,
    create,
    import_chapter,
    publication_resources,
    validate_stylesheet,
)
from epubkit.tools.styles import (
    StylesheetData,
    css,
    edit_embedded,
    edit_inline,
    embedded_node,
    query_rule_rows,
)
from epubkit.transaction import output_path, sync_directory

APPLICATION_ID = 0x45504B54
SCHEMA_VERSION = 1
MAX_DRAFT_BYTES = 64 * 1024**2
MAX_DATABASE_BYTES = 256 * 1024**2
SCHEMA = {
    "book": """CREATE TABLE book (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        identifier TEXT NOT NULL,
        layout TEXT NOT NULL CHECK (layout IN ('reflowable', 'pre-paginated')),
        revision INTEGER NOT NULL CHECK (revision >= 0),
        cover TEXT
    ) STRICT""",
    "metadata": """CREATE TABLE metadata (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        value TEXT NOT NULL
    ) STRICT""",
    "resources": """CREATE TABLE resources (
        path TEXT PRIMARY KEY,
        path_key TEXT NOT NULL UNIQUE,
        media_type TEXT NOT NULL,
        data BLOB NOT NULL,
        sha256 TEXT NOT NULL CHECK (length(sha256) = 64)
    ) STRICT""",
    "chapters": """CREATE TABLE chapters (
        id TEXT PRIMARY KEY,
        resource TEXT NOT NULL UNIQUE REFERENCES resources(path),
        title TEXT NOT NULL,
        position INTEGER NOT NULL CHECK (position >= 0),
        nav_depth INTEGER NOT NULL CHECK (nav_depth BETWEEN 0 AND 32),
        viewport TEXT
    ) STRICT""",
    "revisions": """CREATE TABLE revisions (
        revision INTEGER PRIMARY KEY,
        operations TEXT NOT NULL
    ) STRICT""",
}
Revision = Annotated[int, Field(ge=0)]
ChapterID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]


class DraftMetadata(Contract):
    title: Annotated[str, Field(min_length=1, max_length=1000)]
    language: Annotated[str, Field(min_length=1, max_length=128)]
    extra: Annotated[list[CreateMetadata], Field(max_length=1000)] = Field(
        default_factory=list
    )
    creators: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=1000)]],
        Field(max_length=100),
    ] = Field(default_factory=list)


class DraftCreate(Contract):
    operation: Literal["draft.create"]
    output: str
    metadata: DraftMetadata
    layout: Literal["reflowable", "pre-paginated"] = "reflowable"
    identifier: Annotated[str, Field(min_length=1, max_length=1000)] | None = None


class DraftChapterPut(Contract):
    operation: Literal["draft.chapter_put"]
    id: ChapterID
    chapter: CreateChapter
    expected_sha256: SHA256 | None = None


class DraftChapterRemove(Contract):
    operation: Literal["draft.chapter_remove"]
    id: ChapterID
    expected_sha256: SHA256


class DraftReorder(Contract):
    operation: Literal["draft.reorder"]
    order: Annotated[list[ChapterID], Field(max_length=1000)]


class DraftMetadataSet(Contract):
    operation: Literal["draft.metadata_set"]
    metadata: DraftMetadata


class DraftAssetPut(Contract):
    operation: Literal["draft.asset_put"]
    asset: CreateImage | CreateStylesheet | CreateFont
    expected_sha256: SHA256 | None = None


class DraftAssetRemove(Contract):
    operation: Literal["draft.asset_remove"]
    resource: str
    expected_sha256: SHA256


class DraftCoverSet(Contract):
    operation: Literal["draft.cover_set"]
    cover: CreateCover | None


DraftOperation = Annotated[
    DraftChapterPut
    | DraftChapterRemove
    | DraftReorder
    | DraftMetadataSet
    | DraftAssetPut
    | DraftAssetRemove
    | DraftCoverSet
    | TextReplace
    | TextRangeReplace
    | NodeEdit
    | NodeMoveBetween
    | ChapterSplit
    | ChapterMerge
    | NodeTransfer
    | AttributeEdit
    | StyleReplace
    | RuleEdit
    | DeclarationEdit
    | InlineDeclarationEdit,
    Field(discriminator="operation"),
]


class DraftEdit(Contract):
    operation: Literal["draft.edit"]
    source: str
    expected_revision: Revision
    operations: Annotated[list[DraftOperation], Field(min_length=1, max_length=1000)]


class DraftQuery(Contract):
    operation: Literal["draft.query"]
    source: str
    kind: Literal[
        "summary",
        "chapters",
        "resources",
        "text",
        "native",
        "references",
        "fonts",
        "integrity",
    ] = "summary"
    characters: Annotated[str, Field(max_length=10_000)] | None = None
    native: QueryRequest | None = None
    resource: str | None = None
    offset: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 20
    text_offset: Annotated[int, Field(ge=0)] = 0
    text_limit: Annotated[int, Field(ge=1, le=100_000)] = 10_000


class DraftPublish(Contract):
    operation: Literal["draft.publish"]
    source: str
    expected_revision: Revision
    output: str
    prepare: bool = False


class DraftBackup(Contract):
    operation: Literal["draft.backup", "draft.restore"]
    source: str
    expected_revision: Revision
    output: str


class DraftRecover(Contract):
    operation: Literal["draft.recover"]
    source: str
    expected_revision: Revision


DraftRequest = DraftCreate | DraftEdit | DraftPublish | DraftBackup | DraftRecover


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_metadata(metadata: DraftMetadata) -> None:
    if any(
        not value.strip()
        for value in [
            metadata.title,
            metadata.language,
            *metadata.creators,
            *(field.value for field in metadata.extra),
        ]
    ):
        raise EPUBError("INVALID_METADATA", "Draft metadata must not be blank")


def connect(path: Path, mode: str) -> sqlite3.Connection:
    connection = sqlite3.connect(
        path.as_uri() + "?mode=" + mode, uri=True, autocommit=True, timeout=5
    )
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA trusted_schema=OFF")
        connection.execute("PRAGMA foreign_keys=ON")
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_XML_BYTES + 65536)
        return connection
    except BaseException:
        connection.close()
        raise


@contextmanager
def workspace(source: str, *, write: bool = False) -> Generator[sqlite3.Connection]:
    path = Path(source).absolute()
    if path.suffix.lower() != ".epubkit" or path.is_symlink() or not path.is_file():
        raise EPUBError("INVALID_DRAFT", "Expected an existing regular .epubkit file")
    if path.stat().st_size > MAX_DATABASE_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Draft database exceeds byte limit")
    try:
        connection = connect(path, "rw" if write else "ro")
        try:
            if write:
                page_size = connection.execute("PRAGMA page_size").fetchone()[0]
                pages = MAX_DATABASE_BYTES // page_size
                connection.execute(f"PRAGMA max_page_count={pages}")
            if connection.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise EPUBError("INVALID_DRAFT", "Draft requires DELETE journal mode")
            if write:
                connection.execute("PRAGMA synchronous=FULL")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            if (
                connection.execute("PRAGMA application_id").fetchone()[0]
                != APPLICATION_ID
                or connection.execute("PRAGMA user_version").fetchone()[0]
                != SCHEMA_VERSION
            ):
                raise EPUBError("INVALID_DRAFT", "Unsupported draft identity or schema")
            tables = {
                row["name"]: row["sql"]
                for row in connection.execute(
                    "SELECT name, sql FROM sqlite_schema WHERE sql IS NOT NULL"
                )
            }
            if tables != SCHEMA:
                raise EPUBError("INVALID_DRAFT", "Unexpected draft schema")
            yield connection
            connection.execute("COMMIT")
        finally:
            connection.close()
    except sqlite3.Error as exc:
        name = getattr(exc, "sqlite_errorname", "")
        if name == "SQLITE_READONLY_ROLLBACK":
            raise EPUBError(
                "DRAFT_RECOVERY_REQUIRED",
                "Interrupted draft requires authorized draft.recover",
                {"sqlite_error": name},
            ) from exc
        if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
            raise EPUBError("DRAFT_BUSY", "Draft is locked by another process") from exc
        raise EPUBError("DRAFT_DATABASE", str(exc)) from exc


def metadata_for(connection: sqlite3.Connection) -> DraftMetadata:
    row = connection.execute("SELECT value FROM metadata WHERE id=1").fetchone()
    if row is None:
        raise EPUBError("INVALID_DRAFT", "Missing draft metadata")
    return DraftMetadata.model_validate_json(row["value"])


def book_for(connection: sqlite3.Connection) -> sqlite3.Row:
    row = connection.execute("SELECT * FROM book WHERE id=1").fetchone()
    if row is None:
        raise EPUBError("INVALID_DRAFT", "Missing draft book")
    return row


def require_revision(book: sqlite3.Row, expected: int) -> None:
    if book["revision"] != expected:
        raise EPUBError(
            "STALE_DRAFT",
            "Draft revision differs",
            {"current_revision": book["revision"]},
        )


def create_draft(request: DraftCreate) -> dict[str, object]:
    check_metadata(request.metadata)
    identifier = request.identifier or f"urn:uuid:{uuid4()}"
    if not identifier.strip():
        raise EPUBError("INVALID_METADATA", "Identifier must not be blank")
    output = output_path(request.output, suffix=".epubkit")
    try:
        with TemporaryDirectory(dir=output.parent, prefix=".epubkit-draft-") as temp:
            candidate = Path(temp) / "draft.epubkit"
            connection = connect(candidate, "rwc")
            try:
                connection.execute("PRAGMA journal_mode=DELETE")
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
                connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
                for statement in SCHEMA.values():
                    connection.execute(statement)
                connection.execute(
                    "INSERT INTO book VALUES (1, ?, ?, 0, NULL)",
                    (identifier, request.layout),
                )
                connection.execute(
                    "INSERT INTO metadata VALUES (1, ?)",
                    (request.metadata.model_dump_json(),),
                )
                connection.execute("INSERT INTO revisions VALUES (0, '[]')")
                connection.execute("COMMIT")
            finally:
                connection.close()
            candidate.chmod(0o600)
            try:
                os.link(candidate, output, follow_symlinks=False)
            except FileExistsError as exc:
                raise EPUBError("OUTPUT_CONFLICT", "Draft already exists") from exc
    except sqlite3.Error as exc:
        raise EPUBError("DRAFT_DATABASE", str(exc)) from exc
    result: dict[str, object] = {"path": str(output), "revision": 0}
    try:
        sync_directory(output.parent)
    except OSError as exc:
        result["durability_issue"] = str(exc)
    return result


def put_resource(
    connection: sqlite3.Connection,
    path: str,
    media: str,
    data: bytes,
    expected: str | None,
) -> None:
    row = connection.execute(
        "SELECT path, media_type, sha256 FROM resources WHERE path_key=?",
        (path.casefold(),),
    ).fetchone()
    if row is None:
        if expected is not None:
            raise EPUBError("STALE_TARGET", "Draft resource is missing")
        connection.execute(
            "INSERT INTO resources VALUES (?, ?, ?, ?, ?)",
            (path, path.casefold(), media, data, checksum(data)),
        )
    else:
        if row["path"] != path or row["media_type"] != media:
            raise EPUBError("OUTPUT_CONFLICT", "Draft resource path conflicts")
        if expected != row["sha256"]:
            raise EPUBError("STALE_TARGET", "Draft resource digest differs")
        connection.execute(
            "UPDATE resources SET data=?, sha256=? WHERE path=?",
            (data, checksum(data), path),
        )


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
        from epubkit.tools.fonts import FONT_FORMAT_MEDIA, verify_embedding_font

        format = Path(asset.filename).suffix[1:]
        verify_embedding_font(data, format)
        media = FONT_FORMAT_MEDIA[format]
        path = "EPUB/fonts/" + asset.filename
    else:
        media = "text/css"
        validate_stylesheet(data)
        path = "EPUB/styles/" + asset.filename
    put_resource(connection, path, media, data, operation.expected_sha256)


def resource_for(connection: sqlite3.Connection, resource: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM resources WHERE path=?", (resource,)
    ).fetchone()
    if row is None:
        raise EPUBError("INVALID_TARGET", "Draft resource does not exist")
    if checksum(row["data"]) != row["sha256"]:
        raise EPUBError("INVALID_DRAFT", "Resource digest mismatch")
    return row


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


def edit_native(connection: sqlite3.Connection, operation: NativeEdit) -> None:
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
        edits.replace(operation)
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
    from epubkit.engine import validate_query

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


def check_limits(connection: sqlite3.Connection) -> None:
    count, size = connection.execute(
        "SELECT count(*), coalesce(sum(length(data)), 0) FROM resources"
    ).fetchone()
    if count > 3000 or size > MAX_DRAFT_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Draft resource count or size exceeds limit")
    if connection.execute("SELECT count(*) FROM chapters").fetchone()[0] > 1000:
        raise EPUBError("RESOURCE_LIMIT", "Draft chapter count exceeds limit")


def edit_draft(request: DraftEdit) -> dict[str, object]:
    with workspace(request.source, write=True) as connection:
        book = book_for(connection)
        require_revision(book, request.expected_revision)
        tags = []
        for operation in request.operations:
            if isinstance(operation, DraftChapterPut):
                put_chapter(connection, book, operation)
            elif isinstance(operation, DraftAssetPut):
                put_asset(connection, operation)
            elif isinstance(operation, DraftAssetRemove):
                row = resource_for(connection, operation.resource)
                if row["media_type"] == "application/xhtml+xml":
                    raise EPUBError("INVALID_TARGET", "Use chapter removal for XHTML")
                if row["sha256"] != operation.expected_sha256:
                    raise EPUBError("STALE_TARGET", "Asset digest differs")
                cover = connection.execute(
                    "SELECT cover FROM book WHERE id=1"
                ).fetchone()[0]
                if cover is not None and operation.resource == (
                    "EPUB/images/" + CreateCover.model_validate_json(cover).filename
                ):
                    raise EPUBError(
                        "INVALID_COVER", "Clear the cover declaration first"
                    )
                connection.execute(
                    "DELETE FROM resources WHERE path=?", (operation.resource,)
                )
            elif isinstance(operation, DraftMetadataSet):
                check_metadata(operation.metadata)
                connection.execute(
                    "UPDATE metadata SET value=? WHERE id=1",
                    (operation.metadata.model_dump_json(),),
                )
            elif isinstance(operation, DraftCoverSet):
                cover = operation.cover
                if cover is not None:
                    row = connection.execute(
                        "SELECT media_type FROM resources WHERE path=?",
                        ("EPUB/images/" + cover.filename,),
                    ).fetchone()
                    if row is None or not row["media_type"].startswith("image/"):
                        raise EPUBError("INVALID_COVER", "Cover image is not in draft")
                    if (cover.viewport is not None) != (
                        book["layout"] == "pre-paginated"
                    ):
                        raise EPUBError("INVALID_VIEWPORT", "Invalid cover viewport")
                connection.execute(
                    "UPDATE book SET cover=? WHERE id=1",
                    (cover.model_dump_json() if cover is not None else None,),
                )
            elif isinstance(operation, DraftChapterRemove):
                row = connection.execute(
                    "SELECT resource, sha256 FROM chapters JOIN resources "
                    "ON resource=path WHERE chapters.id=?",
                    (operation.id,),
                ).fetchone()
                if row is None or row["sha256"] != operation.expected_sha256:
                    raise EPUBError("STALE_TARGET", "Chapter digest differs")
                connection.execute("DELETE FROM chapters WHERE id=?", (operation.id,))
                connection.execute(
                    "DELETE FROM resources WHERE path=?", (row["resource"],)
                )
            elif isinstance(operation, DraftReorder):
                ids = {row[0] for row in connection.execute("SELECT id FROM chapters")}
                if len(operation.order) != len(ids) or set(operation.order) != ids:
                    raise EPUBError("INVALID_ORDER", "Expected an exact chapter order")
                connection.executemany(
                    "UPDATE chapters SET position=? WHERE id=?",
                    enumerate(operation.order),
                )
            elif isinstance(operation, (ChapterSplit, ChapterMerge, NodeMoveBetween)):
                edit_structure(connection, operation)
            else:
                edit_native(connection, operation)
            tags.append(operation.operation)
            check_limits(connection)
        revision = request.expected_revision + 1
        connection.execute("UPDATE book SET revision=? WHERE id=1", (revision,))
        connection.execute(
            "INSERT INTO revisions VALUES (?, ?)",
            (revision, json.dumps(tags)),
        )
    return {"path": request.source, "revision": revision, "operations": tags}


def check_integrity(connection: sqlite3.Connection, book: sqlite3.Row) -> None:
    check_limits(connection)
    if connection.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
        raise EPUBError("INVALID_DRAFT", "SQLite integrity check failed")
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise EPUBError("INVALID_DRAFT", "Draft foreign key violation")
    check_metadata(metadata_for(connection))
    if not book["identifier"].strip():
        raise EPUBError("INVALID_DRAFT", "Missing book identifier")
    count, low, high = connection.execute(
        "SELECT count(*), min(revision), max(revision) FROM revisions"
    ).fetchone()
    if (count, low, high) != (book["revision"] + 1, 0, book["revision"]):
        raise EPUBError("INVALID_DRAFT", "Draft revision history is inconsistent")
    chapters = {
        row["resource"]: row for row in connection.execute("SELECT * FROM chapters")
    }
    if len({row["position"] for row in chapters.values()}) != len(chapters):
        raise EPUBError("INVALID_DRAFT", "Duplicate chapter positions")
    cover = (
        CreateCover.model_validate_json(book["cover"])
        if book["cover"] is not None
        else None
    )
    paths: set[str] = set()
    for row in connection.execute(
        "SELECT path, path_key, media_type, data, sha256 FROM resources"
    ):
        resource = row["path"]
        filename = resource.rsplit("/", 1)[-1]
        if resource.casefold() != row["path_key"] or row["path_key"] in paths:
            raise EPUBError("INVALID_DRAFT", "Invalid resource path key")
        paths.add(row["path_key"])
        if checksum(row["data"]) != row["sha256"]:
            raise EPUBError("INVALID_DRAFT", f"Resource digest mismatch: {resource}")
        fields = {"source": resource, "sha256": row["sha256"], "filename": filename}
        media = row["media_type"]
        if media == "application/xhtml+xml" and resource == "EPUB/text/" + filename:
            chapter = chapters.pop(resource, None)
            if chapter is None:
                raise EPUBError("INVALID_DRAFT", "Unassociated chapter resource")
            viewport = (
                Viewport.model_validate_json(chapter["viewport"])
                if chapter["viewport"] is not None
                else None
            )
            CreateChapter.model_validate(
                {
                    **fields,
                    "title": chapter["title"],
                    "format": "xhtml",
                    "nav_depth": chapter["nav_depth"],
                    "viewport": viewport,
                }
            )
            if (viewport is not None) != (book["layout"] == "pre-paginated"):
                raise EPUBError("INVALID_DRAFT", "Chapter viewport differs from layout")
        elif media == "text/css" and resource == "EPUB/styles/" + filename:
            CreateStylesheet.model_validate(fields)
        elif resource == "EPUB/images/" + filename and (
            IMAGE_TYPES.get(Path(filename).suffix) == media
        ):
            CreateImage.model_validate(fields)
        elif resource == "EPUB/fonts/" + filename:
            from epubkit.tools.fonts import FONT_FORMAT_MEDIA

            CreateFont.model_validate({**fields, "license_confirmed": True})
            if FONT_FORMAT_MEDIA.get(Path(filename).suffix[1:]) != media:
                raise EPUBError("INVALID_DRAFT", "Font media type differs")
        else:
            raise EPUBError("INVALID_DRAFT", "Invalid draft resource path or media")
    if chapters:
        raise EPUBError("INVALID_DRAFT", "Missing chapter resources")
    if cover is not None:
        row = resource_for(connection, "EPUB/images/" + cover.filename)
        if not row["media_type"].startswith("image/") or (
            (cover.viewport is not None) != (book["layout"] == "pre-paginated")
        ):
            raise EPUBError("INVALID_DRAFT", "Invalid cover declaration")


def recover_draft(request: DraftRecover) -> dict[str, object]:
    with workspace(request.source, write=True) as connection:
        book = book_for(connection)
        require_revision(book, request.expected_revision)
        check_integrity(connection, book)
    return {
        "path": request.source,
        "revision": request.expected_revision,
        "accepted": True,
    }


def backup_draft(request: DraftBackup) -> dict[str, object]:
    output = output_path(request.output, suffix=".epubkit")
    try:
        with TemporaryDirectory(dir=output.parent, prefix=".epubkit-backup-") as temp:
            candidate = Path(temp) / "backup.epubkit"
            with workspace(request.source) as source:
                book = book_for(source)
                require_revision(book, request.expected_revision)
                check_integrity(source, book)
                destination = connect(candidate, "rwc")
                try:
                    source.backup(destination)
                finally:
                    destination.close()
            with workspace(str(candidate)) as copied:
                book = book_for(copied)
                require_revision(book, request.expected_revision)
                check_integrity(copied, book)
            candidate.chmod(0o600)
            with candidate.open("rb") as stream:
                os.fsync(stream.fileno())
            try:
                os.link(candidate, output, follow_symlinks=False)
            except FileExistsError as exc:
                raise EPUBError(
                    "OUTPUT_CONFLICT", "Backup output already exists"
                ) from exc
    except sqlite3.Error as exc:
        raise EPUBError("DRAFT_DATABASE", str(exc)) from exc
    result: dict[str, object] = {
        "path": str(output),
        "revision": request.expected_revision,
        "sha256": path_digest(output),
    }
    try:
        sync_directory(output.parent)
    except OSError as exc:
        result["durability_issue"] = str(exc)
    return result


def query_draft(request: DraftQuery) -> dict[str, object]:
    with workspace(request.source) as connection:
        book = book_for(connection)
        result: dict[str, object] = {"revision": book["revision"]}
        if request.kind == "native":
            if request.native is None or request.native.source != request.source:
                raise EPUBError(
                    "INVALID_QUERY", "Native query must bind the draft source"
                )
            result.update(query_native(connection, request.native))
            return result
        if request.native is not None:
            raise EPUBError(
                "INVALID_QUERY", "Native request requires native query kind"
            )
        if request.kind == "integrity":
            check_integrity(connection, book)
            result["accepted"] = True
            result["schema_version"] = SCHEMA_VERSION
            return result
        if request.kind == "references":
            return query_draft_references(connection, request, book)
        if request.kind == "fonts":
            from epubkit.tools.fonts import inspect_font

            rows = connection.execute(
                "SELECT path, media_type FROM resources WHERE path LIKE 'EPUB/fonts/%' "
                "AND (? IS NULL OR path=?) ORDER BY path LIMIT ? OFFSET ?",
                (request.resource, request.resource, request.limit + 1, request.offset),
            ).fetchall()
            result["fonts"] = [
                inspect_font(
                    row["path"],
                    row["media_type"],
                    resource_for(connection, row["path"])["data"],
                    request.characters,
                ).model_dump()
                for row in rows[: request.limit]
            ]
            result["next_offset"] = (
                request.offset + request.limit if len(rows) > request.limit else None
            )
            return result
        if request.kind == "summary":
            result.update(
                identifier=book["identifier"],
                layout=book["layout"],
                metadata=metadata_for(connection).model_dump(),
                cover=(
                    CreateCover.model_validate_json(book["cover"]).model_dump()
                    if book["cover"] is not None
                    else None
                ),
                chapter_count=connection.execute(
                    "SELECT count(*) FROM chapters"
                ).fetchone()[0],
                resource_count=connection.execute(
                    "SELECT count(*) FROM resources"
                ).fetchone()[0],
            )
            return result
        if request.kind == "text":
            if request.resource is None:
                raise EPUBError("INVALID_QUERY", "Text query requires a resource")
            row = resource_for(connection, request.resource)
            if row["media_type"] not in {
                "application/xhtml+xml",
                "text/css",
            }:
                raise EPUBError("INVALID_TARGET", "Expected a textual draft resource")
            value = row["data"].decode("utf-8-sig")
            end = request.text_offset + request.text_limit
            result.update(
                resource=row["path"],
                sha256=row["sha256"],
                text=value[request.text_offset : end],
                next_offset=end if end < len(value) else None,
            )
            return result
        sql = (
            "SELECT chapters.*, sha256, length(data) AS size FROM chapters "
            "JOIN resources ON resource=path ORDER BY position, id"
            if request.kind == "chapters"
            else "SELECT path, media_type, sha256, length(data) AS size "
            "FROM resources ORDER BY path"
        )
        rows = connection.execute(
            sql + " LIMIT ? OFFSET ?", (request.limit + 1, request.offset)
        ).fetchall()
        result[request.kind] = [dict(row) for row in rows[: request.limit]]
        result["next_offset"] = (
            request.offset + request.limit if len(rows) > request.limit else None
        )
        return result


def snapshot_plan(
    connection: sqlite3.Connection,
    book: sqlite3.Row,
    directory: Path,
    output: str,
    *,
    materials: dict[Path, bytes] | None = None,
) -> CreateRequest:
    def store(target: Path, data: bytes) -> None:
        if materials is None:
            target.write_bytes(data)
        else:
            materials[target] = data


    check_limits(connection)
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise EPUBError("INVALID_DRAFT", "Draft foreign key violation")
    metadata = metadata_for(connection)
    chapters = []
    images = []
    stylesheets = []
    fonts = []
    for row in connection.execute(
        "SELECT chapters.*, data, sha256, media_type FROM chapters "
        "JOIN resources ON resource=path ORDER BY position, id"
    ):
        filename = row["resource"].rsplit("/", 1)[-1]
        if (
            row["resource"] != "EPUB/text/" + filename
            or row["media_type"] != "application/xhtml+xml"
        ):
            raise EPUBError("INVALID_DRAFT", "Invalid chapter resource path")
        target = directory / f"chapter-{len(chapters)}"
        data = row["data"]
        if checksum(data) != row["sha256"]:
            raise EPUBError("INVALID_DRAFT", "Chapter digest mismatch")
        store(target, data)
        chapters.append(
            CreateChapter(
                title=row["title"],
                source=str(target),
                sha256=row["sha256"],
                format="xhtml",
                filename=filename,
                nav_depth=row["nav_depth"],
                viewport=(
                    Viewport.model_validate_json(row["viewport"])
                    if row["viewport"] is not None
                    else None
                ),
            )
        )
    for index, row in enumerate(
        connection.execute(
            "SELECT * FROM resources WHERE media_type != 'application/xhtml+xml' "
            "ORDER BY path"
        )
    ):
        target = directory / f"asset-{index}"
        data = row["data"]
        if checksum(data) != row["sha256"]:
            raise EPUBError("INVALID_DRAFT", "Asset digest mismatch")
        filename = row["path"].rsplit("/", 1)[-1]
        fields = {
            "source": str(target),
            "sha256": row["sha256"],
            "filename": filename,
        }
        if row["media_type"] == "text/css" and row["path"] == (
            "EPUB/styles/" + filename
        ):
            stylesheets.append(CreateStylesheet.model_validate(fields))
        elif row["path"] == "EPUB/images/" + filename and (
            IMAGE_TYPES.get(Path(filename).suffix) == row["media_type"]
        ):
            images.append(CreateImage.model_validate(fields))
        elif row["path"] == "EPUB/fonts/" + filename:
            from epubkit.tools.fonts import FONT_FORMAT_MEDIA

            if FONT_FORMAT_MEDIA.get(Path(filename).suffix[1:]) != row["media_type"]:
                raise EPUBError("INVALID_DRAFT", "Font media type differs")
            fonts.append(
                CreateFont.model_validate({**fields, "license_confirmed": True})
            )
        else:
            raise EPUBError("INVALID_DRAFT", "Unsupported draft resource")
        store(target, data)
    if (
        len(chapters) + len(images) + len(stylesheets) + len(fonts)
        != connection.execute("SELECT count(*) FROM resources").fetchone()[0]
    ):
        raise EPUBError("INVALID_DRAFT", "Unassociated draft resources")
    if not chapters:
        raise EPUBError("INVALID_DRAFT", "Add a chapter before publication")
    return CreateRequest(
        operation="publication.create",
        output=output,
        identifier=book["identifier"],
        layout=book["layout"],
        title=metadata.title,
        language=metadata.language,
        creators=metadata.creators,
        metadata=metadata.extra,
        fonts=fonts,
        chapters=chapters,
        images=images,
        stylesheets=stylesheets,
        cover=(
            CreateCover.model_validate_json(book["cover"])
            if book["cover"] is not None
            else None
        ),
    )


def edit_structure(
    connection: sqlite3.Connection,
    operation: ChapterSplit | ChapterMerge | NodeMoveBetween,
) -> None:
    from epubkit.book.package import Package
    from epubkit.tools.chapters import merge_chapters, split_chapter
    from epubkit.tools.content import move_between
    from epubkit.tools.resources import check_references

    book = book_for(connection)
    rows = connection.execute("SELECT * FROM chapters ORDER BY position, id").fetchall()
    by_path = {row["resource"]: row for row in rows}
    if operation.resource not in by_path:
        raise EPUBError("INVALID_TARGET", "Expected a draft chapter")
    if isinstance(operation, NodeMoveBetween):
        if operation.destination not in by_path:
            raise EPUBError("INVALID_TARGET", "Expected a destination draft chapter")
    else:
        if (
            book["layout"] != "reflowable"
            or book["cover"] is not None
            or any(row["nav_depth"] != 0 for row in rows)
        ):
            raise EPUBError(
                "UNSUPPORTED_NAVIGATION",
                "Draft split and merge require reflowable chapters with a flat TOC and no cover",
            )
        if operation.expected_order != [row["id"] for row in rows]:
            raise EPUBError("STALE_TARGET", "Draft chapter order differs")
        if isinstance(operation, ChapterMerge):
            if operation.following not in by_path:
                raise EPUBError("INVALID_TARGET", "Expected a following draft chapter")
            if operation.migrate_references:
                raise EPUBError(
                    "UNSUPPORTED_NAVIGATION",
                    "Draft merge cannot retain fragment-level TOC entries",
                )
        else:
            if operation.id in {row["id"] for row in rows}:
                raise EPUBError("OUTPUT_CONFLICT", "Draft chapter ID already exists")
            filename = operation.destination.rsplit("/", 1)[-1]
            if operation.destination != "EPUB/text/" + filename:
                raise EPUBError("INVALID_TARGET", "Draft chapter must use EPUB/text")
            CreateChapter(
                title=operation.title,
                source="",
                sha256="0" * 64,
                format="xhtml",
                filename=filename,
            )
    overlay: dict[str, bytes] = {}
    additions: dict[str, bytes] = {}
    deletions: set[str] = set()
    with TemporaryDirectory(prefix="epubkit-draft-structure-") as temp:
        directory = Path(temp)
        candidate = directory / "snapshot.epub"
        plan = snapshot_plan(connection, book, directory, str(candidate))
        build_publication(plan, candidate)
        with ZipFile(candidate) as archive:
            package = Package(archive)
            if isinstance(operation, NodeMoveBetween):
                move_between(package, operation, overlay)
            else:
                order = [entry.idref for entry in package.reading_order()]
                if isinstance(operation, ChapterSplit):
                    translated = operation.model_copy(
                        update={"expected_order": order, "id": "split-" + uuid4().hex}
                    )
                    split_chapter(package, translated, overlay, additions)
                else:
                    translated = operation.model_copy(update={"expected_order": order})
                    merge_chapters(package, translated, overlay, deletions)
    for resource, data in overlay.items():
        if resource == "EPUB/nav.xhtml" and not isinstance(operation, NodeMoveBetween):
            continue
        row = resource_for(connection, resource)
        put_resource(connection, resource, row["media_type"], data, row["sha256"])
    if isinstance(operation, ChapterSplit):
        data = additions[operation.destination]
        position = by_path[operation.resource]["position"]
        connection.execute(
            "UPDATE chapters SET position=position+1 WHERE position>?", (position,)
        )
        put_resource(
            connection, operation.destination, "application/xhtml+xml", data, None
        )
        connection.execute(
            "INSERT INTO chapters VALUES (?, ?, ?, ?, 0, NULL)",
            (operation.id, operation.destination, operation.title, position + 1),
        )
    elif isinstance(operation, ChapterMerge):
        if deletions != {operation.following}:
            raise EPUBError("INVALID_DRAFT", "Unexpected chapter deletions")
        connection.execute(
            "DELETE FROM chapters WHERE resource=?", (operation.following,)
        )
        connection.execute("DELETE FROM resources WHERE path=?", (operation.following,))
    with TemporaryDirectory(prefix="epubkit-draft-check-") as temp:
        directory = Path(temp)
        candidate = directory / "snapshot.epub"
        plan = snapshot_plan(connection, book, directory, str(candidate))
        build_publication(plan, candidate)
        with ZipFile(candidate) as archive:
            check_references(Package(archive))


def query_draft_references(
    connection: sqlite3.Connection, request: DraftQuery, book: sqlite3.Row
) -> dict[str, object]:
    from epubkit.book.package import Package
    from epubkit.tools.resources import query_references

    if connection.execute("SELECT count(*) FROM chapters").fetchone()[0] == 0:
        return {
            "revision": book["revision"],
            "references": [],
            "issues": ["No chapters"],
        }
    materials: dict[Path, bytes] = {}
    plan = snapshot_plan(
        connection, book, Path("snapshot"), "", materials=materials
    )

    def reader(
        source: str, expected: str, limit: int, label: str
    ) -> tuple[Path, bytes]:
        path = Path(source)
        data = materials.pop(path)
        if len(data) > limit:
            raise EPUBError("RESOURCE_LIMIT", f"{label} source exceeds byte limit")
        if checksum(data) != expected:
            raise EPUBError("STALE_SOURCE", f"{label} source digest differs")
        return path, data

    resources, _ = publication_resources(plan, reader)
    archive = ArchiveView(None)
    archive.apply({}, {}, {"mimetype": MIMETYPE, **resources}, set())
    result = query_references(
        Package(archive),
        QueryRequest(
            source=request.source,
            kind="references",
            resource=request.resource,
            offset=request.offset,
            limit=request.limit,
        ),
    )
    return {"revision": book["revision"], **result.model_dump(exclude_defaults=True)}


def publish_draft(request: DraftPublish) -> EditResult:
    with TemporaryDirectory(prefix="epubkit-draft-publish-") as temp:
        with workspace(request.source) as connection:
            book = book_for(connection)
            require_revision(book, request.expected_revision)
            plan = snapshot_plan(connection, book, Path(temp), request.output)
            if request.prepare:
                source = Path(request.source).absolute()
                return create(
                    plan,
                    prepare=True,
                    preview_binding=(request, [(source, path_digest(source))]),
                    extra_change=Change(
                        field="draft.publish",
                        resource=str(source),
                        before=str(request.expected_revision),
                        after=None,
                    ),
                )
        result = create(plan)
        result.changes.append(
            Change(
                field="draft.publish",
                resource=request.source,
                before=str(request.expected_revision),
                after=None,
            )
        )
        return result


def execute_draft(request: DraftRequest) -> object:
    if isinstance(request, DraftCreate):
        return create_draft(request)
    if isinstance(request, DraftEdit):
        return edit_draft(request)
    if isinstance(request, DraftBackup):
        return backup_draft(request)
    if isinstance(request, DraftRecover):
        return recover_draft(request)
    return publish_draft(request)


def draft_specs(schema: bool) -> dict[str, object]:
    result: dict[str, object] = {
        "draft_operations": [
            "draft.create",
            "draft.edit",
            "draft.publish",
            "draft.query",
            "draft.backup",
            "draft.restore",
            "draft.recover",
        ]
    }
    if schema:
        result["draft_request_schema"] = TypeAdapter(DraftRequest).json_schema()
        result["draft_query_schema"] = DraftQuery.model_json_schema()
    return result
