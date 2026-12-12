import hashlib
import json
import os
import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from epubkit.book.archive import MAX_XML_BYTES, path_digest, require_source_digest
from epubkit.book.package import FONT_FORMAT_MEDIA, IMAGE_TYPES
from epubkit.draft.contracts import (
    DraftBackup,
    DraftCreate,
    DraftMetadata,
    DraftRecover,
    DraftUndo,
)
from epubkit.models import (
    CreateChapter,
    CreateCover,
    CreateFont,
    CreateImage,
    CreateStylesheet,
    EPUBError,
    Viewport,
)
from epubkit.publication.atomic import output_path, sync_directory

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


def book_for(
    connection: sqlite3.Connection,
    expected_revision: int | None = None,
    *,
    integrity: bool = False,
) -> sqlite3.Row:
    row = connection.execute("SELECT * FROM book WHERE id=1").fetchone()
    if row is None:
        raise EPUBError("INVALID_DRAFT", "Missing draft book")
    if expected_revision is not None:
        require_revision(row, expected_revision)
    if integrity:
        check_integrity(connection, row)
    return row


def require_revision(book: sqlite3.Row, expected: int) -> None:
    if book["revision"] != expected:
        raise EPUBError(
            "STALE_DRAFT",
            "Draft revision differs",
            {
                "expected": expected,
                "actual": book["revision"],
                "current_revision": book["revision"],
                "recovery": {
                    "action": "review_and_requery",
                    "source_kind": "draft",
                    "query": {"kind": "summary"},
                },
            },
        )


def sync_draft_result(output: Path, result: dict[str, object]) -> dict[str, object]:
    try:
        sync_directory(output.parent)
    except OSError as exc:
        result["durability_issue"] = str(exc)
    return result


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
    return sync_draft_result(output, {"path": str(output), "revision": 0})


def chapter_row(connection: sqlite3.Connection, identifier: str) -> sqlite3.Row | None:
    return connection.execute(
        "SELECT resource, sha256 FROM chapters JOIN resources "
        "ON resource=path WHERE chapters.id=?",
        (identifier,),
    ).fetchone()


def chapter_details(row: sqlite3.Row | None) -> dict[str, object]:
    return {
        "actual": {
            "resource": row["resource"] if row is not None else None,
            "expected_sha256": row["sha256"] if row is not None else None,
        }
    }


def put_resource(
    connection: sqlite3.Connection,
    path: str,
    media: str,
    data: bytes,
    expected: str | None,
) -> str:
    row = connection.execute(
        "SELECT path, media_type, sha256 FROM resources WHERE path_key=?",
        (path.casefold(),),
    ).fetchone()
    if row is None:
        if expected is not None:
            raise EPUBError(
                "STALE_TARGET",
                "Draft resource is missing",
                {"actual": {"resource": path, "expected_sha256": None}},
            )
        digest = checksum(data)
        connection.execute(
            "INSERT INTO resources VALUES (?, ?, ?, ?, ?)",
            (path, path.casefold(), media, data, digest),
        )
    else:
        if row["path"] != path or row["media_type"] != media:
            raise EPUBError("OUTPUT_CONFLICT", "Draft resource path conflicts")
        if expected != row["sha256"]:
            raise EPUBError(
                "STALE_TARGET",
                "Draft resource digest differs",
                {"actual": {"resource": path, "expected_sha256": row["sha256"]}},
            )
        digest = checksum(data)
        connection.execute(
            "UPDATE resources SET data=?, sha256=? WHERE path=?",
            (data, digest, path),
        )
    return digest


def verified_resource_data(row: sqlite3.Row, message: str) -> bytes:
    data = row["data"]
    if checksum(data) != row["sha256"]:
        raise EPUBError("INVALID_DRAFT", message)
    return data


def resource_for(connection: sqlite3.Connection, resource: str) -> sqlite3.Row:
    row = connection.execute(
        "SELECT * FROM resources WHERE path=?", (resource,)
    ).fetchone()
    if row is None:
        raise EPUBError("INVALID_TARGET", "Draft resource does not exist")
    verified_resource_data(row, "Resource digest mismatch")
    return row


def check_limits(connection: sqlite3.Connection) -> None:
    count, size = connection.execute(
        "SELECT count(*), coalesce(sum(length(data)), 0) FROM resources"
    ).fetchone()
    if count > 3000 or size > MAX_DRAFT_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Draft resource count or size exceeds limit")
    if connection.execute("SELECT count(*) FROM chapters").fetchone()[0] > 1000:
        raise EPUBError("RESOURCE_LIMIT", "Draft chapter count exceeds limit")


def chapter_contract(chapter: sqlite3.Row, source: str, digest: str) -> CreateChapter:
    return CreateChapter(
        title=chapter["title"],
        source=source,
        sha256=digest,
        format="xhtml",
        filename=chapter["resource"].rsplit("/", 1)[-1],
        nav_depth=chapter["nav_depth"],
        viewport=(
            Viewport.model_validate_json(chapter["viewport"])
            if chapter["viewport"] is not None
            else None
        ),
    )


def asset_contract(
    row: sqlite3.Row, source: str, *, integrity: bool = False
) -> CreateStylesheet | CreateImage | CreateFont:
    resource, media = row["path"], row["media_type"]
    filename = resource.rsplit("/", 1)[-1]
    fields = {"source": source, "sha256": row["sha256"], "filename": filename}
    if media == "text/css" and resource == "EPUB/styles/" + filename:
        return CreateStylesheet.model_validate(fields)
    if resource == "EPUB/images/" + filename and (
        IMAGE_TYPES.get(Path(filename).suffix) == media
    ):
        return CreateImage.model_validate(fields)
    if resource == "EPUB/fonts/" + filename:
        matches = FONT_FORMAT_MEDIA.get(Path(filename).suffix[1:]) == media
        if not integrity and not matches:
            raise EPUBError("INVALID_DRAFT", "Font media type differs")
        font = CreateFont.model_validate({**fields, "license_confirmed": True})
        if not matches:
            raise EPUBError("INVALID_DRAFT", "Font media type differs")
        return font
    message = (
        "Invalid draft resource path or media"
        if integrity
        else "Unsupported draft resource"
    )
    raise EPUBError("INVALID_DRAFT", message)


def check_foreign_keys(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise EPUBError("INVALID_DRAFT", "Draft foreign key violation")


def check_integrity(connection: sqlite3.Connection, book: sqlite3.Row) -> None:
    check_limits(connection)
    if connection.execute("PRAGMA integrity_check(1)").fetchone()[0] != "ok":
        raise EPUBError("INVALID_DRAFT", "SQLite integrity check failed")
    check_foreign_keys(connection)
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
        verified_resource_data(row, f"Resource digest mismatch: {resource}")
        media = row["media_type"]
        if media == "application/xhtml+xml" and resource == "EPUB/text/" + filename:
            chapter = chapters.pop(resource, None)
            if chapter is None:
                raise EPUBError("INVALID_DRAFT", "Unassociated chapter resource")
            contract = chapter_contract(chapter, resource, row["sha256"])
            if (contract.viewport is not None) != (book["layout"] == "pre-paginated"):
                raise EPUBError("INVALID_DRAFT", "Chapter viewport differs from layout")
        else:
            asset_contract(row, resource, integrity=True)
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
        book_for(connection, request.expected_revision, integrity=True)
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
                book_for(source, request.expected_revision, integrity=True)
                destination = connect(candidate, "rwc")
                try:
                    source.backup(destination)
                finally:
                    destination.close()
            with workspace(str(candidate)) as copied:
                book_for(copied, request.expected_revision, integrity=True)
            candidate.chmod(0o600)
            with candidate.open("rb") as stream:
                os.fsync(stream.fileno())
            backup_sha256 = path_digest(candidate)
            try:
                os.link(candidate, output, follow_symlinks=False)
            except FileExistsError as exc:
                raise EPUBError(
                    "OUTPUT_CONFLICT", "Backup output already exists"
                ) from exc
    except sqlite3.Error as exc:
        raise EPUBError("DRAFT_DATABASE", str(exc)) from exc
    return sync_draft_result(
        output,
        {
            "path": str(output),
            "revision": request.expected_revision,
            "sha256": backup_sha256,
        },
    )


def undo_draft(request: DraftUndo) -> dict[str, object]:
    checkpoint = Path(request.checkpoint).absolute()
    source = Path(request.source).absolute()
    if (
        not checkpoint.is_file()
        or checkpoint.is_symlink()
        or not source.is_file()
        or source.samefile(checkpoint)
        or request.checkpoint_revision >= request.expected_revision
    ):
        raise EPUBError("INVALID_CHECKPOINT", "Expected a distinct earlier checkpoint")
    with workspace(request.source, write=True) as connection:
        book = book_for(connection, request.expected_revision, integrity=True)
        with workspace(request.checkpoint) as saved:
            old = book_for(saved, request.checkpoint_revision, integrity=True)
            if (
                old["identifier"] != book["identifier"]
                or old["layout"] != book["layout"]
            ):
                raise EPUBError("INVALID_CHECKPOINT", "Checkpoint identity differs")
            require_source_digest(
                request.checkpoint_sha256,
                path_digest(checkpoint),
                "Checkpoint digest differs",
                stale_code="STALE_TARGET",
            )
            connection.execute("DELETE FROM chapters")
            connection.execute("DELETE FROM resources")
            connection.executemany(
                "INSERT INTO resources VALUES (?, ?, ?, ?, ?)",
                saved.execute(
                    "SELECT path, path_key, media_type, data, sha256 FROM resources"
                ),
            )
            connection.executemany(
                "INSERT INTO chapters VALUES (?, ?, ?, ?, ?, ?)",
                saved.execute(
                    "SELECT id, resource, title, position, nav_depth, viewport FROM chapters"
                ),
            )
            connection.execute(
                "UPDATE metadata SET value=? WHERE id=1",
                (metadata_for(saved).model_dump_json(),),
            )
            revision = request.expected_revision + 1
            connection.execute(
                "UPDATE book SET cover=?, revision=? WHERE id=1",
                (old["cover"], revision),
            )
            connection.execute(
                "INSERT INTO revisions VALUES (?, ?)",
                (revision, json.dumps(["draft.undo", f"checkpoint:{old['revision']}"])),
            )
            check_integrity(connection, book_for(connection))
            require_source_digest(
                request.checkpoint_sha256,
                path_digest(checkpoint),
                "Checkpoint changed during undo",
                stale_code="STALE_TARGET",
            )
    return {
        "path": request.source,
        "revision": revision,
        "restored_revision": request.checkpoint_revision,
        "checkpoint_sha256": request.checkpoint_sha256,
    }
