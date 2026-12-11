from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, get_args
from zipfile import ZipFile

from epubkit.book.archive import (
    MAX_XML_BYTES,
    check_archive,
    digest,
    open_regular,
    path_digest,
    require_source_digest,
)
from epubkit.models import (
    CreateRequest,
    EditRequest,
    EPUBError,
    ExportRequest,
    Inspection,
    MetadataField,
    Operation,
    PreviewAction,
    PreviewPrepare,
    PreviewRecover,
    QueryRequest,
    QueryResult,
)
from epubkit.models.base import operation_schema, operation_tags
from epubkit.models.edit import EditRequestFields
from epubkit.models.query import (
    BatchQuery,
    QueryKind,
    QueryOptions,
    ResourceInfo,
    SpineEntry,
    query_schema,
    validate_query,
)

if TYPE_CHECKING:
    from epubkit.book.package import Package


def inspect_book(
    source: Path,
    include_digest: bool = False,
    cover_digest: bool = False,
    repairable: bool = False,
) -> Inspection:
    from epubkit.book.package import Package

    with open_regular(source) as stream:
        sha256 = digest(stream) if include_digest else None
        with ZipFile(stream) as archive:
            issue = check_archive(archive, repairable=repairable)
            result = Package(archive).inspect(sha256, cover_digest)
            result.container_issue = issue
        if sha256 is not None:
            require_source_digest(
                sha256, path_digest(source), "Source changed during inspection"
            )
        return result


def query_package(
    package: Package,
    request: QueryRequest,
    reader: Callable[[str], Any] | None = None,
    *,
    spine_rows: list[SpineEntry] | None = None,
    resource_rows: list[ResourceInfo] | None = None,
) -> QueryResult:
    if request.kind == "spine":
        values = package.reading_order() if spine_rows is None else spine_rows
        end = request.offset + request.limit
        page = values[request.offset : end]
        return QueryResult(
            spine=(
                page
                if spine_rows is None
                else [row.model_copy(deep=True) for row in page]
            ),
            next_offset=end if end < len(values) else None,
        )
    if request.kind == "resources":
        resources = package.resources() if resource_rows is None else resource_rows
        if request.resource is not None:
            resources = [
                item for item in resources if item.resource == request.resource
            ]
        end = request.offset + request.limit
        resource_page = resources[request.offset : end]
        if resource_rows is not None:
            resource_page = [row.model_copy(deep=True) for row in resource_page]
        if request.include_digest:
            from epubkit.book.archive import member_digest

            for item in resource_page:
                if item.resource is not None:
                    item.sha256 = member_digest(package.archive, item.resource)
        return QueryResult(
            resources=resource_page,
            next_offset=end if end < len(resources) else None,
        )

    if request.kind == "content":
        from epubkit.tools.content.document import query_content

        return query_content(package, request, reader)

    if request.kind == "styles":
        from epubkit.tools.css.styles import query_styles

        return query_styles(package, request)

    if request.kind == "selector":
        from epubkit.tools.css.styles import query_selector

        return query_selector(package, request)

    if request.kind == "style_inventory":
        from epubkit.tools.css.styles import query_style_inventory

        return query_style_inventory(package, request)

    if request.kind == "style_dependencies":
        from epubkit.tools.css.dependencies import query_dependencies

        return query_dependencies(package, request)

    if request.kind == "font_usage":
        from epubkit.tools.fonts.usage import query_font_usage

        return query_font_usage(package, request)

    if request.kind == "style_cascade":
        from epubkit.tools.css.cascade import query_cascade

        return query_cascade(package, request)

    if request.kind == "bytes":
        from epubkit.tools.resources.assets import query_bytes

        return query_bytes(package, request)

    if request.kind == "package":
        from epubkit.tools.package_edit import query_package_nodes

        return query_package_nodes(package, request)

    if request.kind == "metadata":
        from epubkit.tools.metadata import query_metadata

        return query_metadata(package, request)

    if request.kind == "nodes":
        from epubkit.tools.content.document import query_nodes

        return query_nodes(package, request, reader)

    if request.kind == "rules":
        from epubkit.tools.css.styles import query_rules

        return query_rules(package, request)

    if request.kind == "font_references":
        from epubkit.tools.fonts.core import query_font_references

        return query_font_references(package, request)

    if request.kind == "fonts":
        from epubkit.tools.fonts.core import query_fonts

        return query_fonts(package, request)

    if request.kind == "unused":
        from epubkit.tools.resources.references import query_unused

        return query_unused(package, request)

    if request.kind == "references":
        from epubkit.tools.resources.references import query_references

        return query_references(package, request)

    if request.kind == "navigation":
        from epubkit.tools.navigation import query_navigation

        return query_navigation(package, request)

    raise EPUBError("INVALID_QUERY", "Unknown query kind")


def query_book(request: QueryRequest) -> QueryResult:
    from epubkit.book.package import Package

    validate_query(request)
    source = Path(request.source)
    with open_regular(source) as stream:
        sha256 = digest(stream) if request.include_digest else None
        with ZipFile(stream) as archive:
            check_archive(archive, repairable=request.repairable)
            package = Package(archive)
            result = query_package(package, request)
        if sha256 is not None:
            require_source_digest(
                sha256, path_digest(source), "Source changed during query"
            )
    result.source_sha256 = sha256
    return result


def query_many(
    package: Package,
    queries: list[QueryOptions],
    *,
    source: str,
    repairable: bool = False,
    sha256: str | None = None,
) -> list[QueryResult]:
    from epubkit.tools.content.document import read_document

    @lru_cache(maxsize=4)
    def small_document(resource: str) -> Any:
        return read_document(package, resource)

    @lru_cache(maxsize=1)
    def large_document(resource: str) -> Any:
        return read_document(package, resource)

    def reader(resource: str) -> Any:
        if package.archive.getinfo(resource).file_size <= 2 * 1024**2:
            return small_document(resource)
        return large_document(resource)

    requests = []
    reference_groups: dict[str | None, list[tuple[int, QueryRequest]]] = {}
    for index, options in enumerate(queries):
        try:
            validate_query(options)
        except EPUBError as exc:
            exc.details = {**(exc.details or {}), "query_index": index}
            raise
        request = QueryRequest(
            source=source, repairable=repairable, **options.model_dump()
        )
        requests.append(request)
        if request.kind == "references":
            reference_groups.setdefault(request.resource, []).append((index, request))
    reuse_spine = sum(query.kind == "spine" for query in requests) > 1
    reuse_resources = sum(query.kind == "resources" for query in requests) > 1
    spine_rows = None
    resource_rows = None
    results = []
    reference_results: dict[int, QueryResult] = {}
    size = 0
    for index, query in enumerate(requests):
        try:
            if query.kind == "references":
                if index not in reference_results:
                    from epubkit.tools.resources.references import (
                        query_reference_pages,
                    )

                    group = reference_groups.pop(query.resource)
                    pages = query_reference_pages(
                        package, [request for _, request in group]
                    )
                    reference_results.update(
                        (key, page) for (key, _), page in zip(group, pages, strict=True)
                    )
                result = reference_results.pop(index)
            else:
                if query.kind == "spine" and reuse_spine and spine_rows is None:
                    spine_rows = package.reading_order()
                if (
                    query.kind == "resources"
                    and reuse_resources
                    and resource_rows is None
                ):
                    resource_rows = package.resources()
                result = query_package(
                    package,
                    query,
                    reader,
                    spine_rows=spine_rows,
                    resource_rows=resource_rows,
                )
            if query.include_digest:
                result.source_sha256 = sha256
            size += len(result.model_dump_json().encode("utf-8"))
            if size > MAX_XML_BYTES:
                raise EPUBError("RESOURCE_LIMIT", "Batch result exceeds limit")
            results.append(result)
        except EPUBError as exc:
            exc.details = {**(exc.details or {}), "query_index": index}
            raise
    small_document.cache_clear()
    large_document.cache_clear()
    return results


def query_batch(request: BatchQuery, *, compact: bool = False) -> dict[str, object]:
    from epubkit.book.package import Package

    source = Path(request.source)
    with open_regular(source) as stream:
        sha256 = digest(stream)
        if request.source_sha256 is not None:
            require_source_digest(
                request.source_sha256,
                sha256,
                "Source digest differs from batch precondition",
            )
        with ZipFile(stream) as archive:
            check_archive(archive, repairable=request.repairable)
            package = Package(archive)
            results = query_many(
                package,
                request.queries,
                source=request.source,
                repairable=request.repairable,
                sha256=sha256,
            )
        require_source_digest(
            sha256, path_digest(source), "Source changed during batch query"
        )
    return {
        "source_sha256": sha256,
        "results": [
            result.compact_dump() if compact else result.model_dump()
            for result in results
        ],
    }


def tool_specs(
    schema: bool, category: str | None = None, operation: str | None = None
) -> dict[str, object]:
    from epubkit.draft import draft_specs

    if operation is not None:
        prefix = operation.partition(".")[0]
        if category is not None and category != prefix:
            raise EPUBError("INVALID_QUERY", "Operation differs from category")
        category = prefix

    def selected_tag(tag: str) -> bool:
        return tag.partition(".")[0] == category and (
            operation is None or tag == operation
        )

    if category is not None:
        models = [
            model
            for model in get_args(Operation)
            if any(selected_tag(tag) for tag in operation_tags(model))
        ]
        if models:
            selected: dict[str, object] = {
                "category": category,
                "operations": [
                    tag
                    for model in models
                    for tag in operation_tags(model)
                    if selected_tag(tag)
                ],
            }
            if schema:
                selected["operation_schemas"] = {
                    model.__name__: operation_schema(model, operation)
                    for model in models
                }
                selected["edit_request_fields"] = EditRequestFields.model_json_schema()[
                    "properties"
                ]
            return selected
        if category == "query":
            if operation not in (None, "query.batch"):
                kind = operation.removeprefix("query.")
                if kind not in get_args(QueryKind):
                    raise EPUBError("INVALID_QUERY", "Unknown query operation")
                return {
                    "category": category,
                    "query_kinds": [kind],
                    **({"query_schema": query_schema(kind)} if schema else {}),
                }
            return {
                "category": category,
                "operations": ["query.batch"],
                "query_kinds": list(get_args(QueryKind)),
                **(
                    {
                        **(
                            {"query_schema": QueryRequest.model_json_schema()}
                            if operation is None
                            else {}
                        ),
                        "batch_query_schema": BatchQuery.model_json_schema(),
                    }
                    if schema
                    else {}
                ),
            }
        if category == "draft":
            return draft_specs(schema, operation)
        groups = {
            "publication": (CreateRequest, ExportRequest),
            "transaction": (PreviewPrepare, PreviewAction, PreviewRecover),
        }
        if category not in groups:
            raise EPUBError("INVALID_QUERY", "Unknown operation category")
        group = [
            model
            for model in groups[category]
            if any(selected_tag(tag) for tag in operation_tags(model))
        ]
        if not group:
            raise EPUBError("INVALID_QUERY", "Unknown operation")
        return {
            "category": category,
            "operations": [
                tag
                for model in group
                for tag in operation_tags(model)
                if selected_tag(tag)
            ],
            **(
                {
                    "operation_schemas": {
                        model.__name__: operation_schema(model, operation)
                        for model in group
                    }
                }
                if schema
                else {}
            ),
        }
    result: dict[str, object] = {
        "query_operations": ["query.batch"],
        "query_kinds": list(get_args(QueryKind)),
        "categories": sorted(
            {
                tag.partition(".")[0]
                for model in get_args(Operation)
                for tag in operation_tags(model)
            }
            | {"query", "publication", "transaction", "draft"}
        ),
        "operations": [
            tag for model in get_args(Operation) for tag in operation_tags(model)
        ],
        "implemented_fields": list(get_args(MetadataField)),
        "publication_operations": [
            tag
            for model in (CreateRequest, ExportRequest)
            for tag in operation_tags(model)
        ],
        "transaction_operations": [
            tag
            for model in (PreviewPrepare, PreviewAction, PreviewRecover)
            for tag in operation_tags(model)
        ],
    }
    if schema:
        result["request_schema"] = EditRequest.model_json_schema()
        result["query_schema"] = QueryRequest.model_json_schema()
        result["batch_query_schema"] = BatchQuery.model_json_schema()
        result["create_schema"] = CreateRequest.model_json_schema()
        result["export_schema"] = ExportRequest.model_json_schema()
        result["prepare_schema"] = PreviewPrepare.model_json_schema()
        result["preview_action_schema"] = PreviewAction.model_json_schema()
        result["recover_schema"] = PreviewRecover.model_json_schema()
    result.update(draft_specs(schema))
    return result
