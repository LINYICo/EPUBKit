import json
from typing import get_args

from pydantic import TypeAdapter

from epubkit.draft import contracts, store
from epubkit.draft.native import edit_native, put_asset, put_chapter, query_native
from epubkit.draft.snapshot import edit_structure, publish_draft, query_draft_references
from epubkit.models import CreateCover, EPUBError, base, edit
from epubkit.models.query import operation_error
from epubkit.tools.content.editing import text_bindings


def edit_draft(request: contracts.DraftEdit) -> dict[str, object]:
    with store.workspace(request.source, write=True) as connection:
        book = store.book_for(connection, request.expected_revision)
        tags = []
        text_digests = text_bindings(request.operations)
        text_edits = None
        for index, operation in enumerate(request.operations):
            try:
                if isinstance(operation, base.ConditionalOperation):
                    operation.check_fields()
                if not isinstance(operation, edit.TextReplace):
                    text_edits = None
                    if text_digests is not None:
                        text_digests.clear()
                elif text_edits is not None and text_edits.resource != operation.target.resource:
                    text_edits = None
                if isinstance(operation, contracts.DraftChapterPut):
                    put_chapter(connection, book, operation)
                elif isinstance(operation, contracts.DraftAssetPut):
                    put_asset(connection, operation)
                elif isinstance(operation, contracts.DraftAssetRemove):
                    row = store.resource_for(connection, operation.resource)
                    if row["media_type"] == "application/xhtml+xml":
                        raise EPUBError("INVALID_TARGET", "Use chapter removal for XHTML")
                    base.require_target_digest(
                        row["sha256"], operation.expected_sha256, "Asset digest differs"
                    )
                    cover = connection.execute("SELECT cover FROM book WHERE id=1").fetchone()[0]
                    if cover is not None and operation.resource == (
                        "EPUB/images/" + CreateCover.model_validate_json(cover).filename
                    ):
                        raise EPUBError("INVALID_COVER", "Clear the cover declaration first")
                    connection.execute("DELETE FROM resources WHERE path=?", (operation.resource,))
                elif isinstance(operation, contracts.DraftMetadataSet):
                    store.check_metadata(operation.metadata)
                    connection.execute(
                        "UPDATE metadata SET value=? WHERE id=1",
                        (operation.metadata.model_dump_json(),),
                    )
                elif isinstance(operation, contracts.DraftCoverSet):
                    cover = operation.cover
                    if cover is not None:
                        row = connection.execute(
                            "SELECT media_type FROM resources WHERE path=?",
                            ("EPUB/images/" + cover.filename,),
                        ).fetchone()
                        if row is None or not row["media_type"].startswith("image/"):
                            raise EPUBError("INVALID_COVER", "Cover image is not in draft")
                        if (cover.viewport is not None) != (book["layout"] == "pre-paginated"):
                            raise EPUBError("INVALID_VIEWPORT", "Invalid cover viewport")
                    connection.execute(
                        "UPDATE book SET cover=? WHERE id=1",
                        (cover.model_dump_json() if cover is not None else None,),
                    )
                elif isinstance(operation, contracts.DraftChapterRemove):
                    row = store.chapter_row(connection, operation.id)
                    if row is None or row["sha256"] != operation.expected_sha256:
                        raise EPUBError(
                            "STALE_TARGET", "Chapter digest differs", store.chapter_details(row)
                        )
                    connection.execute("DELETE FROM chapters WHERE id=?", (operation.id,))
                    connection.execute("DELETE FROM resources WHERE path=?", (row["resource"],))
                elif isinstance(operation, contracts.DraftReorder):
                    ids = {row[0] for row in connection.execute("SELECT id FROM chapters")}
                    if len(operation.order) != len(ids) or set(operation.order) != ids:
                        raise EPUBError("INVALID_ORDER", "Expected an exact chapter order")
                    connection.executemany(
                        "UPDATE chapters SET position=? WHERE id=?", enumerate(operation.order)
                    )
                elif isinstance(
                    operation, (edit.ChapterSplit, edit.ChapterMerge, edit.NodeMoveBetween)
                ):
                    edit_structure(connection, operation)
                else:
                    text_edits = edit_native(
                        connection, operation, text_digests, index, previous=text_edits
                    )
                tags.append(operation.operation)
                store.check_limits(connection)
            except EPUBError as exc:
                operation_error(exc, index, operation, draft=True)
                if exc.code == "STALE_TARGET" and isinstance(
                    operation,
                    (
                        contracts.DraftChapterPut,
                        contracts.DraftChapterRemove,
                        contracts.DraftAssetPut,
                        contracts.DraftAssetRemove,
                        edit.ChapterSplit,
                        edit.ChapterMerge,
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
                                    operation, (contracts.DraftAssetPut, contracts.DraftAssetRemove)
                                )
                                else "chapters"
                            },
                        },
                    }
                raise
        revision = request.expected_revision + 1
        connection.execute("UPDATE book SET revision=? WHERE id=1", (revision,))
        connection.execute("INSERT INTO revisions VALUES (?, ?)", (revision, json.dumps(tags)))
    return {"path": request.source, "revision": revision, "operations": tags}


def query_draft(request: contracts.DraftQuery) -> dict[str, object]:
    with store.workspace(request.source) as connection:
        book = store.book_for(connection)
        result: dict[str, object] = {"revision": book["revision"]}
        if request.kind == "native":
            if request.native is None or request.native.source != request.source:
                raise EPUBError("INVALID_QUERY", "Native query must bind the draft source")
            result.update(query_native(connection, request.native))
            return result
        if request.native is not None:
            raise EPUBError("INVALID_QUERY", "Native request requires native query kind")
        if request.kind == "integrity":
            store.check_integrity(connection, book)
            result["accepted"] = True
            result["schema_version"] = store.SCHEMA_VERSION
            return result
        if request.kind == "references":
            return query_draft_references(connection, request, book)
        if request.kind == "summary":
            cover = store.cover_for(book)
            result.update(
                identifier=book["identifier"],
                layout=book["layout"],
                metadata=store.metadata_for(connection).model_dump(),
                cover=cover.model_dump() if cover is not None else None,
                chapter_count=connection.execute("SELECT count(*) FROM chapters").fetchone()[0],
                resource_count=connection.execute("SELECT count(*) FROM resources").fetchone()[0],
            )
            return result
        if request.kind == "text":
            if request.resource is None:
                raise EPUBError("INVALID_QUERY", "Text query requires a resource")
            row = store.resource_for(connection, request.resource)
            if row["media_type"] not in {"application/xhtml+xml", "text/css"}:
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
        params: tuple[object, ...] = (request.limit + 1, request.offset)
        if request.kind == "history":
            sql = "SELECT revision, operations FROM revisions ORDER BY revision DESC"
        else:
            order = "path"
            where = []
            if request.kind == "chapters":
                sql = (
                    "SELECT chapters.*, sha256, length(data) AS size FROM chapters "
                    "JOIN resources ON resource=path"
                )
                order = "position, id"
            elif request.kind == "fonts":
                sql = "SELECT path, media_type FROM resources"
                where.append("path LIKE 'EPUB/fonts/%'")
            else:
                sql = "SELECT path, media_type, sha256, length(data) AS size FROM resources"
            if request.resource is not None:
                where.append("path=?")
                params = (request.resource, *params)
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += f" ORDER BY {order}"
        rows = connection.execute(sql + " LIMIT ? OFFSET ?", params).fetchall()
        result["next_offset"] = (
            request.offset + request.limit if len(rows) > request.limit else None
        )
        page = [dict(row) for row in rows[: request.limit]]
        if request.kind == "history":
            for entry in page:
                entry["operations"] = json.loads(entry["operations"])
        elif request.kind == "fonts":
            from epubkit.tools.fonts.core import inspect_font

            page = [
                inspect_font(
                    row["path"],
                    row["media_type"],
                    store.resource_for(connection, row["path"])["data"],
                    request.characters,
                ).model_dump()
                for row in page
            ]
        result[request.kind] = page
        return result


def execute_draft(request: contracts.DraftRequest) -> object:
    if isinstance(request, contracts.DraftCreate):
        return store.create_draft(request)
    if isinstance(request, contracts.DraftEdit):
        return edit_draft(request)
    if isinstance(request, contracts.DraftBackup):
        return store.backup_draft(request)
    if isinstance(request, contracts.DraftRecover):
        return store.recover_draft(request)
    if isinstance(request, contracts.DraftUndo):
        return store.undo_draft(request)
    return publish_draft(request)


def draft_specs(schema: bool, operation: str | None = None) -> dict[str, object]:
    models = get_args(contracts.DraftRequest)
    models = (*models[:3], contracts.DraftQuery, *models[3:])
    groups = {
        "draft_operations": models,
        "draft_edit_operations": get_args(get_args(contracts.DraftOperation)[0]),
    }
    if operation is not None:
        for key, group in groups.items():
            for model in group:
                if operation not in base.operation_tags(model):
                    continue
                selected: dict[str, object] = {key: [operation]}
                if schema:
                    selected["operation_schemas"] = {
                        model.__name__: base.operation_schema(model, operation)
                    }
                    if key == "draft_edit_operations":
                        selected["draft_edit_request_fields"] = {
                            name: field
                            for name, field in contracts.DraftEdit.model_json_schema()[
                                "properties"
                            ].items()
                            if name != "operations"
                        }
                return selected
        raise EPUBError("INVALID_QUERY", "Unknown draft operation")
    result: dict[str, object] = {
        key: [tag for model in group for tag in base.operation_tags(model)]
        for key, group in groups.items()
    }
    if schema:
        result["draft_request_schema"] = TypeAdapter(contracts.DraftRequest).json_schema()
        result["draft_query_schema"] = contracts.DraftQuery.model_json_schema()
    return result
