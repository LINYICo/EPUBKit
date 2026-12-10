from pathlib import Path
from typing import TYPE_CHECKING, get_args
from zipfile import ZipFile

from epubkit.book.archive import check_archive, digest, open_regular, path_digest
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
from epubkit.models.base import operation_tags
from epubkit.models.query import validate_query as validate_query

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
        if sha256 is not None and path_digest(source) != sha256:
            raise EPUBError("STALE_SOURCE", "Source changed during inspection")
        return result


def query_package(package: Package, request: QueryRequest) -> QueryResult:
    if request.kind == "spine":
        values = package.reading_order()
        end = request.offset + request.limit
        return QueryResult(
            spine=values[request.offset : end],
            next_offset=end if end < len(values) else None,
        )
    if request.kind == "resources":
        resources = package.resources()
        if request.resource is not None:
            resources = [
                item
                for item in resources
                if item.resource == request.resource
            ]
        end = request.offset + request.limit
        page = resources[request.offset : end]
        if request.include_digest:
            from epubkit.book.archive import member_digest

            for item in page:
                if item.resource is not None:
                    item.sha256 = member_digest(package.archive, item.resource)
        return QueryResult(
            resources=page,
            next_offset=end if end < len(resources) else None,
        )

    if request.kind == "content":
        from epubkit.tools.content.document import query_content

        return query_content(package, request)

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

    if request.kind == "metadata":
        from epubkit.tools.metadata import query_metadata

        return query_metadata(package, request)

    if request.kind == "nodes":
        from epubkit.tools.content.document import query_nodes

        return query_nodes(package, request)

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
        if sha256 is not None and path_digest(source) != sha256:
            raise EPUBError("STALE_SOURCE", "Source changed during query")
    result.source_sha256 = sha256
    return result


def tool_specs(schema: bool) -> dict[str, object]:
    from epubkit.draft import draft_specs

    result: dict[str, object] = {
        "operations": [
            tag
            for model in get_args(Operation)
            for tag in operation_tags(model)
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
        result["create_schema"] = CreateRequest.model_json_schema()
        result["export_schema"] = ExportRequest.model_json_schema()
        result["prepare_schema"] = PreviewPrepare.model_json_schema()
        result["preview_action_schema"] = PreviewAction.model_json_schema()
        result["recover_schema"] = PreviewRecover.model_json_schema()
    result.update(draft_specs(schema))
    return result
