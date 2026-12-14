from collections.abc import Generator, Iterator
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path
from typing import get_args
from zipfile import ZipFile

from epubkit import models
from epubkit.book import archive as storage
from epubkit.book.archive import MAX_XML_BYTES, path_digest
from epubkit.models import EPUBError, QueryRequest, QueryResult
from epubkit.models.base import operation_schema, operation_tags
from epubkit.models.edit import EditRequestFields
from epubkit.models.query import (
    BatchQuery,
    QueryKind,
    page_slice,
    query_schema,
    select_resource,
    validate_query,
)
from epubkit.models.results import PREVIEW_MODELS, PUBLICATION_MODELS
lazy from epubkit import draft
lazy from epubkit.book.package import Package
lazy from epubkit.tools import navigation
lazy from epubkit.tools.content import document
lazy from epubkit.tools.css import styles
lazy from epubkit.tools.fonts import core as fonts
lazy from epubkit.tools.package_edit import query_package_nodes
lazy from epubkit.tools.resources import references
lazy from epubkit.tools.resources.assets import query_bytes


def inspect_book(
    source: Path, include_digest: bool = False, cover_digest: bool = False, repairable: bool = False
) -> models.Inspection:
    with open_package(source, repairable, include_digest, "inspection") as (package, sha256, issue):
        result = package.inspect(sha256, cover_digest)
        result.container_issue = issue
        return result


@contextmanager
def open_package(
    source: Path, repairable: bool, include_digest: bool, action: str, expected: str | None = None
) -> Generator[tuple[Package, str | None, str | None]]:
    with storage.open_regular(source) as stream:
        sha256 = storage.digest(stream) if include_digest or expected is not None else None
        if expected is not None:
            assert sha256 is not None
            storage.require_source_digest(
                expected, sha256, "Source digest differs from batch precondition"
            )
        with ZipFile(stream) as archive:
            issue = storage.check_archive(archive, repairable=repairable)
            yield Package(archive), sha256, issue
        if sha256 is not None:
            storage.require_source_digest(
                sha256, path_digest(source), f"Source changed during {action}"
            )


class QuerySession:
    def __init__(self, package: Package, requests: list[QueryRequest] | None = None):
        self.package = package
        self.requests = requests
        self.last = {q.kind: q for q in requests or ()}
        self.reader: document.BatchDocuments | None = None

    @cached_property
    def resources(self) -> list[models.ResourceInfo]:
        return self.package.resources()

    @cached_property
    def spine(self) -> list[models.SpineEntry]:
        return self.package.reading_order()

    @cached_property
    def nav_reader(self) -> navigation.NavigationReader:
        return navigation.NavigationReader(self.package)

    @cached_property
    def stylesheets(self) -> styles.StylesheetReader:
        return styles.StylesheetReader(self.package, self.resources, self.requests)

    def query(self, request: QueryRequest, index: int = 0) -> QueryResult:
        package = self.package
        if request.kind == "spine":
            page, next_offset = page_slice(self.spine, request)
            if self.last.get("spine", request) is not request:
                page = [row.model_copy(deep=True) for row in page]
            return QueryResult(spine=page, next_offset=next_offset)
        if request.kind in ("resources", "unused"):
            issues: list[str] = []
            if request.kind == "unused":
                resources, issues = references.unused_images(package)
            else:
                resources = self.resources
            page, following = page_slice(select_resource(resources, request.resource), request)
            if request.include_digest:
                for item in page:
                    if item.resource is not None and item.sha256 is None:
                        item.sha256 = storage.member_digest(package.archive, item.resource)
            if request.kind == "resources" and self.requests is not None:
                update = None if request.include_digest else {"sha256": None}
                page = [item.model_copy(deep=True, update=update) for item in page]
            return QueryResult(resources=page, issues=issues, next_offset=following)

        if request.kind in ("content", "nodes"):
            if self.requests is not None:
                if self.reader is None:
                    self.reader = document.BatchDocuments(package, self.requests)
                self.reader.index = index
            return document.query_content(package, request, self.reader)

        if request.kind == "selector":
            return styles.query_selector(package, request)
        if request.kind == "rules" and request.path is not None:
            return styles.query_embedded_rules(package, request)
        if request.kind in ("rules", "style_inventory"):
            return self.stylesheets.query(request)

        if request.kind == "bytes":
            return query_bytes(package, request)

        if request.kind in ("package", "metadata"):
            return query_package_nodes(package, request)

        if request.kind == "fonts":
            return fonts.query_fonts(package, request, self.resources)

        if request.kind == "references":
            return references.query_references(package, request)

        if request.kind == "navigation":
            result = self.nav_reader.query(request)
            if self.last.get("navigation") is request:
                del self.nav_reader
            return result

        raise EPUBError("INVALID_QUERY", "Unknown query kind")


def query_book(request: QueryRequest) -> QueryResult:
    validate_query(request)
    with open_package(
        Path(request.source), request.repairable, request.include_digest, "query"
    ) as (package, sha256, _):
        result = QuerySession(package).query(request)
    result.source_sha256 = sha256
    return result


def query_many(
    package: Package,
    queries: list[models.query.QueryOptions],
    *,
    source: str,
    repairable: bool = False,
    sha256: str | None = None,
) -> list[QueryResult]:
    requests = []
    reference_groups: dict[str | None, list[QueryRequest]] = {}
    for index, options in enumerate(queries):
        try:
            validate_query(options)
        except EPUBError as exc:
            exc.details = {**(exc.details or {}), "query_index": index}
            raise
        request = QueryRequest(source=source, repairable=repairable, **options.model_dump())
        requests.append(request)
        if request.kind == "references":
            reference_groups.setdefault(request.resource, []).append(request)
    session = QuerySession(package, requests)
    results = []
    reference_results: dict[str | None, Iterator[QueryResult]] = {}
    size = 0
    for index, query in enumerate(requests):
        try:
            if query.kind == "references":
                target = query.resource
                if target not in reference_results:
                    reference_results[target] = iter(
                        references.query_reference_pages(package, reference_groups.pop(target))
                    )
                result = next(reference_results[target])
            else:
                result = session.query(query, index)
            if query.include_digest:
                result.source_sha256 = sha256
            size += len(result.model_dump_json().encode("utf-8"))
            if size > MAX_XML_BYTES:
                raise EPUBError("RESOURCE_LIMIT", "Batch result exceeds limit")
            results.append(result)
        except EPUBError as exc:
            exc.details = {**(exc.details or {}), "query_index": index}
            raise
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
            for model in groups.get(category, get_args(models.Operation))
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
    tags = [*operation_tags(model) for model in get_args(models.Operation)]
    result: dict[str, object] = {
        "query_operations": ["query.batch"],
        "query_kinds": list(get_args(QueryKind)),
        "categories": sorted(
            {tag.partition(".")[0] for tag in tags}
            | {"query", "publication", "transaction", "draft"}
        ),
        "operations": tags,
        "implemented_fields": list(get_args(models.MetadataField)),
        "publication_operations": [*operation_tags(model) for model in PUBLICATION_MODELS],
        "transaction_operations": [*operation_tags(model) for model in PREVIEW_MODELS],
    }
    if schema:
        for name, model in (
            ("request", models.EditRequest),
            ("query", QueryRequest),
            ("batch_query", BatchQuery),
            ("create", models.CreateRequest),
            ("export", models.ExportRequest),
            ("prepare", models.PreviewPrepare),
            ("preview_action", models.PreviewAction),
            ("recover", models.PreviewRecover),
        ):
            result[name + "_schema"] = model.model_json_schema()
    result.update(draft.draft_specs(schema))
    return result
