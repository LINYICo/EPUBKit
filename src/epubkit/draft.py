import hashlib
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import Field, TypeAdapter

from epubkit.book.archive import MAX_XML_BYTES, read_input
from epubkit.book.package import xml_bytes
from epubkit.models import (
    SHA256,
    Contract,
    CreateChapter,
    CreateCover,
    CreateImage,
    CreateRequest,
    CreateStylesheet,
    EditResult,
    EPUBError,
    Viewport,
)
from epubkit.tools.content import parse_document
from epubkit.tools.images import verify_image
from epubkit.tools.publication import (
    IMAGE_TYPES,
    add_viewport,
    create,
    import_chapter,
    validate_stylesheet,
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
    asset: CreateImage | CreateStylesheet
    expected_sha256: SHA256 | None = None


class DraftCoverSet(Contract):
    operation: Literal["draft.cover_set"]
    cover: CreateCover | None


DraftOperation = Annotated[
    DraftChapterPut
    | DraftChapterRemove
    | DraftReorder
    | DraftMetadataSet
    | DraftAssetPut
    | DraftCoverSet,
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
    kind: Literal["summary", "chapters", "resources", "text"] = "summary"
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


DraftRequest = DraftCreate | DraftEdit | DraftPublish


def checksum(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def check_metadata(metadata: DraftMetadata) -> None:
    if any(
        not value.strip()
        for value in [metadata.title, metadata.language, *metadata.creators]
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
def workspace(source: str, *, write: bool = False) -> Iterator[sqlite3.Connection]:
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
        raise EPUBError("INVALID_VIEWPORT", "Chapter viewport differs from draft layout")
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
    else:
        media = "text/css"
        validate_stylesheet(data)
        path = "EPUB/styles/" + asset.filename
    put_resource(connection, path, media, data, operation.expected_sha256)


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
            else:
                ids = {row[0] for row in connection.execute("SELECT id FROM chapters")}
                if len(operation.order) != len(ids) or set(operation.order) != ids:
                    raise EPUBError("INVALID_ORDER", "Expected an exact chapter order")
                connection.executemany(
                    "UPDATE chapters SET position=? WHERE id=?",
                    enumerate(operation.order),
                )
            tags.append(operation.operation)
            check_limits(connection)
        revision = request.expected_revision + 1
        connection.execute("UPDATE book SET revision=? WHERE id=1", (revision,))
        connection.execute(
            "INSERT INTO revisions VALUES (?, ?)",
            (revision, TypeAdapter(list[str]).dump_json(tags).decode()),
        )
    return {"path": request.source, "revision": revision, "operations": tags}


def query_draft(request: DraftQuery) -> dict[str, object]:
    with workspace(request.source) as connection:
        book = book_for(connection)
        result: dict[str, object] = {"revision": book["revision"]}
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
            row = connection.execute(
                "SELECT * FROM resources WHERE path=?", (request.resource,)
            ).fetchone()
            if row is None or row["media_type"] not in {
                "application/xhtml+xml",
                "text/css",
            }:
                raise EPUBError("INVALID_TARGET", "Expected a textual draft resource")
            data = row["data"]
            if checksum(data) != row["sha256"]:
                raise EPUBError("INVALID_DRAFT", "Resource digest mismatch")
            value = data.decode("utf-8-sig")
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


def publish_draft(request: DraftPublish) -> EditResult:
    with TemporaryDirectory(prefix="epubkit-draft-publish-") as temp:
        directory = Path(temp)
        with workspace(request.source) as connection:
            book = book_for(connection)
            require_revision(book, request.expected_revision)
            check_limits(connection)
            if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise EPUBError("INVALID_DRAFT", "Draft foreign key violation")
            metadata = metadata_for(connection)
            chapters = []
            images = []
            stylesheets = []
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
                target.write_bytes(data)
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
                else:
                    raise EPUBError("INVALID_DRAFT", "Unsupported draft resource")
                target.write_bytes(data)
            if len(chapters) + len(images) + len(stylesheets) != connection.execute(
                "SELECT count(*) FROM resources"
            ).fetchone()[0]:
                raise EPUBError("INVALID_DRAFT", "Unassociated draft resources")
            if not chapters:
                raise EPUBError("INVALID_DRAFT", "Add a chapter before publication")
            plan = CreateRequest(
                operation="publication.create",
                output=request.output,
                identifier=book["identifier"],
                layout=book["layout"],
                title=metadata.title,
                language=metadata.language,
                creators=metadata.creators,
                chapters=chapters,
                images=images,
                stylesheets=stylesheets,
                cover=(
                    CreateCover.model_validate_json(book["cover"])
                    if book["cover"] is not None
                    else None
                ),
            )
        return create(plan)


def execute_draft(request: DraftRequest) -> object:
    if isinstance(request, DraftCreate):
        return create_draft(request)
    if isinstance(request, DraftEdit):
        return edit_draft(request)
    return publish_draft(request)


def draft_specs(schema: bool) -> dict[str, object]:
    result: dict[str, object] = {
        "draft_operations": ["draft.create", "draft.edit", "draft.publish", "draft.query"]
    }
    if schema:
        result["draft_request_schema"] = TypeAdapter(DraftRequest).json_schema()
        result["draft_query_schema"] = DraftQuery.model_json_schema()
    return result
