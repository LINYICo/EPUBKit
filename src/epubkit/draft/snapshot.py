import sqlite3
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

from epubkit.book.archive import (
    MIMETYPE,
    ArchiveView,
    path_digest,
    require_source_digest,
    write_candidate,
)
from epubkit.book.package import Package
from epubkit.draft.contracts import DraftPublish, DraftQuery
from epubkit.draft.store import (
    book_for,
    check_limits,
    checksum,
    metadata_for,
    put_resource,
    require_revision,
    resource_for,
    workspace,
)
from epubkit.models import (
    Change,
    ChapterMerge,
    ChapterSplit,
    CreateChapter,
    CreateCover,
    CreateFont,
    CreateImage,
    CreateRequest,
    CreateStylesheet,
    EditResult,
    EPUBError,
    NodeMoveBetween,
    QueryRequest,
    Viewport,
)
from epubkit.publication.build import IMAGE_TYPES, create, publication_resources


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
            from epubkit.tools.fonts.core import FONT_FORMAT_MEDIA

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


@contextmanager
def snapshot_package(
    connection: sqlite3.Connection, book: sqlite3.Row, *, disk_fallback: bool = False
) -> Generator[Package]:
    materials: dict[Path, bytes] = {}
    plan = snapshot_plan(connection, book, Path("snapshot"), "", materials=materials)

    def reader(
        source: str, expected: str, limit: int, label: str
    ) -> tuple[Path, bytes]:
        path = Path(source)
        data = materials.pop(path)
        if len(data) > limit:
            raise EPUBError("RESOURCE_LIMIT", f"{label} source exceeds byte limit")
        require_source_digest(
            expected, checksum(data), f"{label} source digest differs"
        )
        return path, data

    resources, _ = publication_resources(plan, reader)
    archive = ArchiveView(None)
    try:
        archive.apply({}, {}, {"mimetype": MIMETYPE, **resources}, set())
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
        write_candidate(None, candidate, {}, additions=resources)
        del resources
        with ZipFile(candidate) as zipped:
            yield Package(zipped)


def edit_structure(
    connection: sqlite3.Connection,
    operation: ChapterSplit | ChapterMerge | NodeMoveBetween,
) -> None:
    from epubkit.tools.content.chapters import (
        merge_chapters,
        move_between,
        split_chapter,
    )
    from epubkit.tools.resources.references import check_references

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
            raise EPUBError(
                "STALE_TARGET",
                "Draft chapter order differs",
                {"actual": {"expected_order": [row["id"] for row in rows]}},
            )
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
    with snapshot_package(connection, book, disk_fallback=True) as package:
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
    del package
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
    with snapshot_package(connection, book, disk_fallback=True) as package:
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
