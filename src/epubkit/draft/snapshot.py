import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from tempfile import SpooledTemporaryFile
from uuid import uuid4
from zipfile import ZipFile

from epubkit import models
from epubkit.book import archive as storage
from epubkit.book.package import Package
from epubkit.draft import store
from epubkit.draft.contracts import DraftPublish, DraftQuery
from epubkit.models import Change, EPUBError, QueryRequest
from epubkit.models.base import reject_if
from epubkit.publication.atomic import output_path
from epubkit.publication.build import finish_creation, publication_resources

SNAPSHOT_MEMORY = 4 * 1024**2


def snapshot_plan(
    connection: sqlite3.Connection,
    book: sqlite3.Row,
    directory: Path | None,
    output: str,
    *,
    materials: dict[Path, tuple[bytes, str]] | None = None,
) -> models.CreateRequest:
    def source(resource: str, name: str) -> str:
        if directory is None:
            return resource
        row = store.resource_for(connection, resource)
        path = directory / name
        if materials is None:
            path.write_bytes(row["data"])
        else:
            materials[path] = row["data"], row["sha256"]
        return str(path)

    store.check_limits(connection)
    store.check_foreign_keys(connection)
    metadata = store.metadata_for(connection)
    chapters = []
    images = []
    stylesheets = []
    fonts = []
    rows = connection.execute(
        "SELECT path, media_type, sha256, chapters.* FROM resources "
        "LEFT JOIN chapters ON resource=path ORDER BY position NULLS LAST, id, path"
    )
    for row in rows:
        resource = row["path"]
        if row["resource"] is not None:
            chapters.append(
                store.chapter_contract(row, source(resource, f"chapter-{len(chapters)}"))
            )
            continue
        reject_if(
            row["media_type"] == "application/xhtml+xml",
            "INVALID_DRAFT",
            "Unassociated draft resources",
        )
        index = len(images) + len(stylesheets) + len(fonts)
        asset = store.asset_contract(row, source(resource, f"asset-{index}"))
        if isinstance(asset, models.CreateStylesheet):
            stylesheets.append(asset)
        elif isinstance(asset, models.CreateImage):
            images.append(asset)
        else:
            fonts.append(asset)
    reject_if(not chapters, "INVALID_DRAFT", "Add a chapter before publication")
    return models.CreateRequest(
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
        cover=store.cover_for(book),
    )


def write_snapshot(
    connection: sqlite3.Connection,
    book: sqlite3.Row,
    archive: ZipFile,
    validated_xhtml: set[str] | None = None,
) -> str:
    def reader(resource: str, expected: str, limit: int, label: str) -> tuple[Path, bytes]:
        row = store.resource_for(connection, resource)
        data = row["data"]
        reject_if(len(data) > limit, "RESOURCE_LIMIT", f"{label} source exceeds byte limit")
        storage.require_source_digest(expected, row["sha256"], f"{label} source digest differs")
        return Path(resource), data

    plan = snapshot_plan(connection, book, None, "")
    publication_resources(plan, archive, reader, validated_xhtml=validated_xhtml)
    return plan.title


@contextmanager
def snapshot_package(
    connection: sqlite3.Connection, book: sqlite3.Row, *, validated_xhtml: set[str] | None = None
) -> Generator[Package]:
    with SpooledTemporaryFile(max_size=SNAPSHOT_MEMORY) as stream:
        with storage.candidate_zip(stream, level=1) as archive:
            write_snapshot(connection, book, archive, validated_xhtml)
        with ZipFile(stream) as archive:
            storage.check_archive(archive)
            yield Package(archive)


def edit_structure(
    connection: sqlite3.Connection,
    operation: models.ChapterSplit | models.ChapterMerge | models.NodeMoveBetween,
) -> None:
    from epubkit.tools.content.chapters import merge_chapters, move_between, split_chapter
    from epubkit.tools.resources.references import check_references

    op = operation
    book = store.book_for(connection)
    rows = connection.execute(
        "SELECT resource, id, nav_depth, position FROM chapters ORDER BY position, id"
    )
    by_path = {row["resource"]: row for row in rows}
    reject_if(op.resource not in by_path, "INVALID_TARGET", "Expected a draft chapter")
    if isinstance(op, models.NodeMoveBetween):
        if op.destination not in by_path:
            raise EPUBError("INVALID_TARGET", "Expected a destination draft chapter")
    else:
        if (
            book["layout"] != "reflowable"
            or book["cover"] is not None
            or any(row["nav_depth"] != 0 for row in by_path.values())
        ):
            raise EPUBError(
                "UNSUPPORTED_NAVIGATION",
                "Draft split and merge require reflowable chapters with a flat TOC and no cover",
            )
        order = [row["id"] for row in by_path.values()]
        if op.expected_order != order:
            raise EPUBError(
                "STALE_TARGET", "Draft chapter order differs", {"actual": {"expected_order": order}}
            )
        if isinstance(op, models.ChapterMerge):
            if op.following not in by_path:
                raise EPUBError("INVALID_TARGET", "Expected a following draft chapter")
            if op.migrate_references:
                raise EPUBError(
                    "UNSUPPORTED_NAVIGATION", "Draft merge cannot retain fragment-level TOC entries"
                )
        else:
            reject_if(op.id in order, "OUTPUT_CONFLICT", "Draft chapter ID already exists")
            filename = op.destination.rsplit("/", 1)[-1]
            if op.destination != "EPUB/text/" + filename:
                raise EPUBError("INVALID_TARGET", "Draft chapter must use EPUB/text")
            models.CreateChapter(
                title=op.title, source="", sha256="0" * 64, format="xhtml", filename=filename
            )
    overlay: dict[str, bytes] = {}
    additions: dict[str, bytes] = {}
    deletions: set[str] = set()
    snapshot = partial(snapshot_package, connection, book, validated_xhtml=set())
    with snapshot() as package:
        if isinstance(op, models.NodeMoveBetween):
            move_between(package, op, overlay)
        else:
            order = [entry.idref for entry in package.reading_order()]
            if isinstance(op, models.ChapterSplit):
                translated = op.model_copy(
                    update={"expected_order": order, "id": "split-" + uuid4().hex}
                )
                split_chapter(package, translated, overlay, additions)
            else:
                translated = op.model_copy(update={"expected_order": order})
                merge_chapters(package, translated, overlay, deletions)
    del package
    if not isinstance(op, models.NodeMoveBetween):
        overlay.pop("EPUB/nav.xhtml", None)
    while overlay:
        store.update_resource(connection, *overlay.popitem())
    if isinstance(op, models.ChapterSplit):
        position = by_path[op.resource]["position"]
        connection.execute("UPDATE chapters SET position=position+1 WHERE position>?", (position,))
        store.put_resource(
            connection, op.destination, "application/xhtml+xml", additions.pop(op.destination), None
        )
        connection.execute(
            "INSERT INTO chapters VALUES (?, ?, ?, ?, 0, NULL)",
            (op.id, op.destination, op.title, position + 1),
        )
    elif isinstance(op, models.ChapterMerge):
        reject_if(deletions != {op.following}, "INVALID_DRAFT", "Unexpected chapter deletions")
        connection.execute("DELETE FROM chapters WHERE resource=?", (op.following,))
        connection.execute("DELETE FROM resources WHERE path=?", (op.following,))
    with snapshot() as package:
        check_references(package)


def query_draft_references(
    connection: sqlite3.Connection, request: DraftQuery, book: sqlite3.Row
) -> dict[str, object]:
    from epubkit.tools.resources.references import query_references

    if connection.execute("SELECT count(*) FROM chapters").fetchone()[0] == 0:
        return {
            "revision": book["revision"],
            "references": [],
            "issues": ["No chapters"],
            "next_offset": None,
            "total": 0,
            "coverage_complete": False,
        }
    with snapshot_package(connection, book) as package:
        result = query_references(
            package,
            QueryRequest(
                source=request.source,
                kind="references",
                resource=request.resource,
                offset=request.offset,
                limit=request.limit,
            ),
        )
    return {"revision": book["revision"], **result.compact_dump()}


def publish_draft(request: DraftPublish) -> models.EditResult:
    output = output_path(request.output)
    source = Path(request.source).absolute()
    with storage.candidate_path(output) as candidate:
        with store.workspace(request.source) as connection:
            book = store.book_for(connection, request.expected_revision)
            inputs = [(source, storage.path_digest(source))] if request.prepare else []
            with storage.candidate_zip(candidate) as archive:
                title = write_snapshot(connection, book, archive)
        change = Change(
            field="draft.publish",
            resource=str(source) if request.prepare else request.source,
            before=str(request.expected_revision),
            after=None,
        )
        return finish_creation(
            candidate, output, request, title, inputs, prepare=request.prepare, extra_change=change
        )
