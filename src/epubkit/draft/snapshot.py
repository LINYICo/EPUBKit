import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from epubkit import models
from epubkit.book import archive as storage
from epubkit.book.archive import ArchiveView
from epubkit.book.package import Package
from epubkit.draft import store
from epubkit.draft.contracts import DraftPublish, DraftQuery
from epubkit.models import Change, EPUBError, QueryRequest
from epubkit.models.base import reject_if
from epubkit.publication.build import create, publication_resources


def snapshot_plan(
    connection: sqlite3.Connection,
    book: sqlite3.Row,
    directory: Path,
    output: str,
    *,
    materials: dict[Path, tuple[bytes, str]] | None = None,
) -> models.CreateRequest:
    def materialize(row: sqlite3.Row, name: str, kind: str) -> str:
        data = store.verified_resource_data(row, f"{kind} digest mismatch")
        target = directory / name
        if materials is None:
            target.write_bytes(data)
        else:
            materials[target] = data, row["sha256"]
        return str(target)

    store.check_limits(connection)
    store.check_foreign_keys(connection)
    metadata = store.metadata_for(connection)
    chapters = []
    images = []
    stylesheets = []
    fonts = []
    for row in connection.execute(
        "SELECT chapters.*, data, sha256, media_type FROM chapters "
        "JOIN resources ON resource=path ORDER BY position, id"
    ):
        source = materialize(row, f"chapter-{len(chapters)}", "Chapter")
        chapters.append(store.chapter_contract(row, source))
    for index, row in enumerate(
        connection.execute(
            "SELECT * FROM resources WHERE media_type != 'application/xhtml+xml' ORDER BY path"
        )
    ):
        asset = store.asset_contract(row, materialize(row, f"asset-{index}", "Asset"))
        if isinstance(asset, models.CreateStylesheet):
            stylesheets.append(asset)
        elif isinstance(asset, models.CreateImage):
            images.append(asset)
        else:
            fonts.append(asset)
    if (
        len(chapters) + len(images) + len(stylesheets) + len(fonts)
        != connection.execute("SELECT count(*) FROM resources").fetchone()[0]
    ):
        raise EPUBError("INVALID_DRAFT", "Unassociated draft resources")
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


@contextmanager
def snapshot_package(
    connection: sqlite3.Connection,
    book: sqlite3.Row,
    *,
    disk_fallback: bool = False,
    validated_xhtml: set[str] | None = None,
) -> Generator[Package]:
    materials: dict[Path, tuple[bytes, str]] = {}
    plan = snapshot_plan(connection, book, Path("snapshot"), "", materials=materials)

    def reader(source: str, expected: str, limit: int, label: str) -> tuple[Path, bytes]:
        path = Path(source)
        data, actual = materials.pop(path)
        if len(data) > limit:
            raise EPUBError("RESOURCE_LIMIT", f"{label} source exceeds byte limit")
        storage.require_source_digest(expected, actual, f"{label} source digest differs")
        return path, data

    resources, _ = publication_resources(plan, reader, validated_xhtml=validated_xhtml)
    archive = ArchiveView(None)
    try:
        archive.apply({}, {}, {"mimetype": storage.MIMETYPE, **resources}, set())
    except EPUBError as exc:
        if not disk_fallback or exc.code != "RESOURCE_LIMIT":
            raise
    else:
        del resources
        yield Package(archive)
        return
    del archive
    with TemporaryDirectory(prefix="epubkit-draft-snapshot-") as temp:
        candidate = Path(temp) / "snapshot.epub"
        storage.write_candidate(None, candidate, {}, additions=resources)
        del resources
        with ZipFile(candidate) as zipped:
            yield Package(zipped)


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
    snapshot = partial(
        snapshot_package, connection, book, disk_fallback=True, validated_xhtml=set()
    )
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
    for resource, data in overlay.items():
        if resource == "EPUB/nav.xhtml" and not isinstance(op, models.NodeMoveBetween):
            continue
        row = store.resource_for(connection, resource)
        store.put_resource(connection, resource, row["media_type"], data, row["sha256"])
    if isinstance(op, models.ChapterSplit):
        data = additions[op.destination]
        position = by_path[op.resource]["position"]
        connection.execute("UPDATE chapters SET position=position+1 WHERE position>?", (position,))
        store.put_resource(connection, op.destination, "application/xhtml+xml", data, None)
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
    with TemporaryDirectory(prefix="epubkit-draft-publish-") as temp:
        with store.workspace(request.source) as connection:
            book = store.book_for(connection, request.expected_revision)
            plan = snapshot_plan(connection, book, Path(temp), request.output)
            change = Change(
                field="draft.publish",
                resource=request.source,
                before=str(request.expected_revision),
                after=None,
            )
            if request.prepare:
                source = Path(request.source).absolute()
                change.resource = str(source)
                return create(
                    plan,
                    prepare=True,
                    preview_binding=(request, [(source, storage.path_digest(source))]),
                    extra_change=change,
                )
        return create(plan, extra_change=change)
