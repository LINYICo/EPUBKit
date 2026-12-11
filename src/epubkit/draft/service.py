import json
from typing import get_args

from pydantic import TypeAdapter

from epubkit.draft.contracts import (
    DraftAssetPut,
    DraftAssetRemove,
    DraftBackup,
    DraftChapterPut,
    DraftChapterRemove,
    DraftCoverSet,
    DraftCreate,
    DraftEdit,
    DraftMetadataSet,
    DraftOperation,
    DraftPublish,
    DraftQuery,
    DraftRecover,
    DraftReorder,
    DraftRequest,
    DraftUndo,
)
from epubkit.draft.native import edit_native, put_asset, put_chapter, query_native
from epubkit.draft.snapshot import edit_structure, publish_draft, query_draft_references
from epubkit.draft.store import (
    SCHEMA_VERSION,
    backup_draft,
    book_for,
    check_integrity,
    check_limits,
    check_metadata,
    create_draft,
    metadata_for,
    recover_draft,
    require_revision,
    resource_for,
    undo_draft,
    workspace,
)
from epubkit.models import (
    ChapterMerge,
    ChapterSplit,
    CreateCover,
    EPUBError,
    NodeMoveBetween,
    TextReplace,
)
from epubkit.models.base import (
    ConditionalOperation,
    operation_error,
    operation_schema,
    operation_tags,
)
from epubkit.tools.content.editing import text_bindings


def edit_draft(request: DraftEdit) -> dict[str, object]:
    with workspace(request.source, write=True) as connection:
        book = book_for(connection)
        require_revision(book, request.expected_revision)
        tags = []
        text_digests = text_bindings(request.operations)
        text_edits = None
        for index, operation in enumerate(request.operations):
            try:
                if isinstance(operation, ConditionalOperation):
                    operation.check_fields()
                if not isinstance(operation, TextReplace):
                    text_edits = None
                    if text_digests is not None:
                        text_digests.clear()
                elif (
                    text_edits is not None
                    and text_edits.resource != operation.target.resource
                ):
                    text_edits = None
                if isinstance(operation, DraftChapterPut):
                    put_chapter(connection, book, operation)
                elif isinstance(operation, DraftAssetPut):
                    put_asset(connection, operation)
                elif isinstance(operation, DraftAssetRemove):
                    row = resource_for(connection, operation.resource)
                    if row["media_type"] == "application/xhtml+xml":
                        raise EPUBError(
                            "INVALID_TARGET", "Use chapter removal for XHTML"
                        )
                    if row["sha256"] != operation.expected_sha256:
                        raise EPUBError(
                            "STALE_TARGET",
                            "Asset digest differs",
                            {"actual": {"expected_sha256": row["sha256"]}},
                        )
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
                            raise EPUBError(
                                "INVALID_COVER", "Cover image is not in draft"
                            )
                        if (cover.viewport is not None) != (
                            book["layout"] == "pre-paginated"
                        ):
                            raise EPUBError(
                                "INVALID_VIEWPORT", "Invalid cover viewport"
                            )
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
                        raise EPUBError(
                            "STALE_TARGET",
                            "Chapter digest differs",
                            {
                                "actual": {
                                    "resource": (
                                        row["resource"] if row is not None else None
                                    ),
                                    "expected_sha256": (
                                        row["sha256"] if row is not None else None
                                    ),
                                }
                            },
                        )
                    connection.execute(
                        "DELETE FROM chapters WHERE id=?", (operation.id,)
                    )
                    connection.execute(
                        "DELETE FROM resources WHERE path=?", (row["resource"],)
                    )
                elif isinstance(operation, DraftReorder):
                    ids = {
                        row[0] for row in connection.execute("SELECT id FROM chapters")
                    }
                    if len(operation.order) != len(ids) or set(operation.order) != ids:
                        raise EPUBError(
                            "INVALID_ORDER", "Expected an exact chapter order"
                        )
                    connection.executemany(
                        "UPDATE chapters SET position=? WHERE id=?",
                        enumerate(operation.order),
                    )
                elif isinstance(
                    operation, (ChapterSplit, ChapterMerge, NodeMoveBetween)
                ):
                    edit_structure(connection, operation)
                else:
                    text_edits = edit_native(
                        connection, operation, text_digests, index, previous=text_edits
                    )
                tags.append(operation.operation)
                check_limits(connection)
            except EPUBError as exc:
                operation_error(exc, index, operation, draft=True)
                if exc.code == "STALE_TARGET" and isinstance(
                    operation,
                    (
                        DraftChapterPut,
                        DraftChapterRemove,
                        DraftAssetPut,
                        DraftAssetRemove,
                        ChapterSplit,
                        ChapterMerge,
                    ),
                ):
                    exc.details = {
                        **(exc.details or {}),
                        "recovery": {
                            "action": "review_and_requery",
                            "source_kind": "draft",
                            "prefix_count": index,
                            "query": {
                                "kind": "resources"
                                if isinstance(
                                    operation, (DraftAssetPut, DraftAssetRemove)
                                )
                                else "chapters"
                            },
                        },
                    }
                raise
        revision = request.expected_revision + 1
        connection.execute("UPDATE book SET revision=? WHERE id=1", (revision,))
        connection.execute(
            "INSERT INTO revisions VALUES (?, ?)",
            (revision, json.dumps(tags)),
        )
    return {"path": request.source, "revision": revision, "operations": tags}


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
        if request.kind == "history":
            rows = connection.execute(
                "SELECT revision, operations FROM revisions "
                "ORDER BY revision DESC LIMIT ? OFFSET ?",
                (request.limit + 1, request.offset),
            ).fetchall()
            result["history"] = [
                {
                    "revision": row["revision"],
                    "operations": json.loads(row["operations"]),
                }
                for row in rows[: request.limit]
            ]
            result["next_offset"] = (
                request.offset + request.limit if len(rows) > request.limit else None
            )
            return result
        if request.kind == "integrity":
            check_integrity(connection, book)
            result["accepted"] = True
            result["schema_version"] = SCHEMA_VERSION
            return result
        if request.kind == "references":
            return query_draft_references(connection, request, book)
        if request.kind == "fonts":
            from epubkit.tools.fonts.core import inspect_font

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
        sql, order = (
            (
                "SELECT chapters.*, sha256, length(data) AS size FROM chapters "
                "JOIN resources ON resource=path",
                "position, id",
            )
            if request.kind == "chapters"
            else (
                "SELECT path, media_type, sha256, length(data) AS size FROM resources",
                "path",
            )
        )
        if request.resource is None:
            parameters = (request.limit + 1, request.offset)
        else:
            sql += " WHERE path=?"
            parameters = (request.resource, request.limit + 1, request.offset)
        rows = connection.execute(
            sql + f" ORDER BY {order} LIMIT ? OFFSET ?", parameters
        ).fetchall()
        result[request.kind] = [dict(row) for row in rows[: request.limit]]
        result["next_offset"] = (
            request.offset + request.limit if len(rows) > request.limit else None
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
    if isinstance(request, DraftUndo):
        return undo_draft(request)
    return publish_draft(request)


def draft_specs(schema: bool, operation: str | None = None) -> dict[str, object]:
    models = (
        DraftCreate,
        DraftEdit,
        DraftPublish,
        DraftQuery,
        DraftBackup,
        DraftRecover,
        DraftUndo,
    )
    if operation is not None:
        for model in models:
            if operation in operation_tags(model):
                selected: dict[str, object] = {"draft_operations": [operation]}
                if schema:
                    selected["operation_schemas"] = {
                        model.__name__: operation_schema(model, operation)
                    }
                return selected
        for model in get_args(get_args(DraftOperation)[0]):
            if operation in operation_tags(model):
                selected = {"draft_edit_operations": [operation]}
                if schema:
                    selected["operation_schemas"] = {
                        model.__name__: operation_schema(model, operation)
                    }
                    selected["draft_edit_request_fields"] = {
                        name: field
                        for name, field in DraftEdit.model_json_schema()[
                            "properties"
                        ].items()
                        if name != "operations"
                    }
                return selected
        raise EPUBError("INVALID_QUERY", "Unknown draft operation")
    result: dict[str, object] = {
        "draft_operations": [tag for model in models for tag in operation_tags(model)],
        "draft_edit_operations": [
            tag
            for model in get_args(get_args(DraftOperation)[0])
            for tag in operation_tags(model)
        ],
    }
    if schema:
        result["draft_request_schema"] = TypeAdapter(DraftRequest).json_schema()
        result["draft_query_schema"] = DraftQuery.model_json_schema()
    return result
