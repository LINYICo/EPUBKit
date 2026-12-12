from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from typing import Any, get_args
from zipfile import ZipFile

from epubkit.book.archive import (
    MAX_XML_BYTES,
    check_archive,
    digest,
    member_digest,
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
    page_slice,
    query_schema,
    validate_query,
)
from epubkit.models.results import PREVIEW_MODELS, PUBLICATION_MODELS
lazy from epubkit import draft
lazy from epubkit.book.package import Package
lazy from epubkit.tools import metadata, navigation
lazy from epubkit.tools.content import document
lazy from epubkit.tools.css import styles
lazy from epubkit.tools.css.dependencies import query_dependencies
lazy from epubkit.tools.fonts import core as fonts
lazy from epubkit.tools.package_edit import query_package_nodes
lazy from epubkit.tools.resources import references
lazy from epubkit.tools.resources.assets import query_bytes


def inspect_book(
    source: Path, include_digest: bool = False, cover_digest: bool = False, repairable: bool = False
) -> Inspection:
    with open_package(source, repairable, include_digest, "inspection") as (package, sha256, issue):
        result = package.inspect(sha256, cover_digest)
        result.container_issue = issue
        return result


@contextmanager
def open_package(
    source: Path, repairable: bool, include_digest: bool, action: str, expected: str | None = None
) -> Generator[tuple[Package, str | None, str | None]]:
    with open_regular(source) as stream:
        sha256 = digest(stream) if include_digest or expected is not None else None
        if expected is not None:
            assert sha256 is not None
            require_source_digest(expected, sha256, "Source digest differs from batch precondition")
        with ZipFile(stream) as archive:
            issue = check_archive(archive, repairable=repairable)
            yield Package(archive), sha256, issue
        if sha256 is not None:
            require_source_digest(sha256, path_digest(source), f"Source changed during {action}")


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
        page, next_offset = page_slice(values, request)
        return QueryResult(
            spine=(page if spine_rows is None else [row.model_copy(deep=True) for row in page]),
            next_offset=next_offset,
        )
    if request.kind in ("resources", "unused"):
        issues: list[str] = []
        if request.kind == "unused":
            resources, issues = references.unused_images(package)
        else:
            resources = package.resources() if resource_rows is None else resource_rows
        if request.resource is not None:
            resources = [item for item in resources if item.resource == request.resource]
        resource_page, next_offset = page_slice(resources, request)
        if request.kind == "resources" and resource_rows is not None:
            resource_page = [row.model_copy(deep=True) for row in resource_page]
        if request.include_digest:
            for item in resource_page:
                if item.resource is not None:
                    item.sha256 = member_digest(package.archive, item.resource)
        return QueryResult(resources=resource_page, issues=issues, next_offset=next_offset)

    if request.kind == "content":
        return document.query_content(package, request, reader)
    if request.kind == "nodes":
        return document.query_nodes(package, request, reader)

    if request.kind in ("selector", "style_inventory", "rules"):
        return {
            "selector": styles.query_selector,
            "style_inventory": styles.query_style_inventory,
            "rules": styles.query_rules,
        }[request.kind](package, request)

    if request.kind == "style_dependencies":
        return query_dependencies(package, request)

    if request.kind == "bytes":
        return query_bytes(package, request)

    if request.kind == "package":
        return query_package_nodes(package, request)

    if request.kind == "metadata":
        return metadata.query_metadata(package, request)

    if request.kind == "fonts":
        return fonts.query_fonts(package, request)

    if request.kind == "references":
        return references.query_references(package, request)

    if request.kind == "navigation":
        return navigation.query_navigation(package, request)

    raise EPUBError("INVALID_QUERY", "Unknown query kind")


def query_book(request: QueryRequest) -> QueryResult:
    validate_query(request)
    with open_package(
        Path(request.source), request.repairable, request.include_digest, "query"
    ) as (package, sha256, _):
        result = query_package(package, request)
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
    @lru_cache(maxsize=4)
    def small_document(resource: str) -> Any:
        return document.read_document(package, resource)

    @lru_cache(maxsize=1)
    def large_document(resource: str) -> Any:
        return document.read_document(package, resource)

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
        request = QueryRequest(source=source, repairable=repairable, **options.model_dump())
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
                    group = reference_groups.pop(query.resource)
                    pages = references.query_reference_pages(
                        package, [request for _, request in group]
                    )
                    reference_results.update(
                        (key, page) for (key, _), page in zip(group, pages, strict=True)
                    )
                result = reference_results.pop(index)
            else:
                if query.kind == "spine" and reuse_spine and spine_rows is None:
                    spine_rows = package.reading_order()
                if query.kind == "resources" and reuse_resources and resource_rows is None:
                    resource_rows = package.resources()
                result = query_package(
                    package, query, reader, spine_rows=spine_rows, resource_rows=resource_rows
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
    with open_package(
        Path(request.source), request.repairable, True, "batch query", request.source_sha256
    ) as (package, sha256, _):
        results = query_many(
            package,
            request.queries,
            source=request.source,
            repairable=request.repairable,
            sha256=sha256,
        )
    return {
        "source_sha256": sha256,
        "results": [
            result.compact_dump() if compact else result.model_dump() for result in results
        ],
    }


def tool_specs(
    schema: bool, category: str | None = None, operation: str | None = None
) -> dict[str, object]:
    if operation is not None:
        prefix = operation.partition(".")[0]
        if category is not None and category != prefix:
            raise EPUBError("INVALID_QUERY", "Operation differs from category")
        category = prefix

    if category is not None:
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
            queries: dict[str, object] = {
                "category": category,
                "operations": ["query.batch"],
                "query_kinds": list(get_args(QueryKind)),
            }
            if schema:
                if operation is None:
                    queries["query_schema"] = QueryRequest.model_json_schema()
                queries["batch_query_schema"] = BatchQuery.model_json_schema()
            return queries
        if category == "draft":
            return draft.draft_specs(schema, operation)
        groups = {"publication": PUBLICATION_MODELS, "transaction": PREVIEW_MODELS}
        by_tag = {
            tag: model
            for model in groups.get(category, get_args(Operation))
            for tag in operation_tags(model)
            if tag.partition(".")[0] == category and operation in (None, tag)
        }
        if not by_tag:
            message = "Unknown operation" if category in groups else "Unknown operation category"
            raise EPUBError("INVALID_QUERY", message)
        selected: dict[str, object] = {"category": category, "operations": list(by_tag)}
        if schema:
            selected["operation_schemas"] = {
                model.__name__: operation_schema(model, operation)
                for model in dict.fromkeys(by_tag.values())
            }
            if category not in groups:
                selected["edit_request_fields"] = EditRequestFields.model_json_schema()[
                    "properties"
                ]
        return selected
    tags = [tag for model in get_args(Operation) for tag in operation_tags(model)]
    result: dict[str, object] = {
        "query_operations": ["query.batch"],
        "query_kinds": list(get_args(QueryKind)),
        "categories": sorted(
            {tag.partition(".")[0] for tag in tags}
            | {"query", "publication", "transaction", "draft"}
        ),
        "operations": tags,
        "implemented_fields": list(get_args(MetadataField)),
        "publication_operations": [
            tag for model in PUBLICATION_MODELS for tag in operation_tags(model)
        ],
        "transaction_operations": [
            tag for model in PREVIEW_MODELS for tag in operation_tags(model)
        ],
    }
    if schema:
        for name, model in (
            ("request", EditRequest),
            ("query", QueryRequest),
            ("batch_query", BatchQuery),
            ("create", CreateRequest),
            ("export", ExportRequest),
            ("prepare", PreviewPrepare),
            ("preview_action", PreviewAction),
            ("recover", PreviewRecover),
        ):
            result[name + "_schema"] = model.model_json_schema()
    result.update(draft.draft_specs(schema))
    return result
