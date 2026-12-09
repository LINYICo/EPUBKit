from pathlib import Path
from typing import get_args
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


def query_book(request: QueryRequest) -> QueryResult:
    from epubkit.book.package import Package
    from epubkit.tools.content import ContentEdits, query_content

    source = Path(request.source)
    with open_regular(source) as stream:
        sha256 = digest(stream) if request.include_digest else None
        with ZipFile(stream) as archive:
            check_archive(archive, repairable=request.repairable)
            package = Package(archive)
            if request.kind != "bytes" and (
                request.byte_offset != 0 or request.byte_limit != 65536
            ):
                raise EPUBError(
                    "INVALID_QUERY", "Byte ranges are only supported by byte queries"
                )
            if request.xpath is not None and (
                request.kind != "nodes" or request.path is not None
            ):
                raise EPUBError(
                    "INVALID_QUERY", "XPath requires a node query without path"
                )
            if request.path is not None and request.kind not in {
                "nodes",
                "metadata",
                "style_cascade",
                "rules",
                "style_dependencies",
                "font_usage",
            }:
                raise EPUBError(
                    "INVALID_QUERY",
                    "Path requires a node, metadata, style or font usage query",
                )
            if request.style_property is not None and request.kind != "style_cascade":
                raise EPUBError("INVALID_QUERY", "Property requires a cascade query")
            if request.media_context is not None and request.kind not in {
                "style_cascade",
                "font_usage",
            }:
                raise EPUBError(
                    "INVALID_QUERY", "Media requires a cascade or font usage query"
                )
            if request.node_scope != "body" and request.kind != "nodes":
                raise EPUBError("INVALID_QUERY", "Node scope requires node query")
            if request.rule_parent and request.kind != "rules":
                raise EPUBError("INVALID_QUERY", "Rule parent requires rules query")
            if request.navigation_section != "toc" and request.kind != "navigation":
                raise EPUBError(
                    "INVALID_QUERY", "Navigation section requires navigation query"
                )
            if request.characters is not None and request.kind not in {
                "fonts",
                "font_usage",
            }:
                raise EPUBError(
                    "INVALID_QUERY", "Characters are only supported by font queries"
                )
            if request.selector is not None and request.kind not in {
                "styles",
                "style_inventory",
                "style_dependencies",
                "selector",
            }:
                raise EPUBError(
                    "INVALID_QUERY", "Selector is only supported by style queries"
                )
            if request.kind == "content":
                result = query_content(package, request)
            else:
                if request.text is not None:
                    raise EPUBError(
                        "INVALID_QUERY", "Text is only supported by content queries"
                    )
                if request.kind == "spine":
                    if request.resource is not None:
                        raise EPUBError(
                            "INVALID_QUERY",
                            "Spine queries do not accept a resource filter",
                        )
                    values = package.reading_order()
                    end = request.offset + request.limit
                    result = QueryResult(
                        spine=values[request.offset : end],
                        next_offset=end if end < len(values) else None,
                    )
                elif request.kind == "resources":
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
                                item.sha256 = member_digest(archive, item.resource)
                    result = QueryResult(
                        resources=page,
                        next_offset=end if end < len(resources) else None,
                    )
                elif request.kind in {"styles", "selector"}:
                    from epubkit.tools.styles import query_selector, query_styles

                    result = (
                        query_styles(package, request)
                        if request.kind == "styles"
                        else query_selector(package, request)
                    )
                elif request.kind == "style_inventory":
                    from epubkit.tools.styles import query_style_inventory

                    result = query_style_inventory(package, request)
                elif request.kind == "style_dependencies":
                    from epubkit.tools.css_dependencies import query_dependencies

                    result = query_dependencies(package, request)
                elif request.kind == "font_usage":
                    from epubkit.tools.font_usage import query_font_usage

                    result = query_font_usage(package, request)
                elif request.kind == "style_cascade":
                    from epubkit.tools.cascade import query_cascade

                    result = query_cascade(package, request)
                elif request.kind == "bytes":
                    from epubkit.tools.assets import query_bytes

                    result = query_bytes(package, request)
                elif request.kind == "metadata":
                    from epubkit.tools.metadata import query_metadata

                    result = query_metadata(package, request)
                elif request.kind == "nodes":
                    from epubkit.tools.content import query_nodes

                    result = query_nodes(package, request)
                elif request.kind == "rules":
                    from epubkit.tools.styles import query_rules

                    result = query_rules(package, request)
                elif request.kind == "font_references":
                    from epubkit.tools.fonts import query_font_references

                    result = query_font_references(package, request)
                elif request.kind == "fonts":
                    from epubkit.tools.fonts import query_fonts

                    result = query_fonts(package, request)
                elif request.kind == "unused":
                    from epubkit.tools.resources import query_unused

                    result = query_unused(package, request)
                elif request.kind == "references":
                    from epubkit.tools.resources import query_references

                    result = query_references(package, request)
                else:
                    from epubkit.tools.navigation import entries, navigation_resources

                    navs = navigation_resources(package)
                    if request.resource is not None:
                        if request.resource not in navs:
                            raise EPUBError(
                                "INVALID_TARGET", "Unknown navigation resource"
                            )
                        navs = {request.resource: navs[request.resource]}
                    edits = ContentEdits(package)
                    matches = []
                    skipped = 0
                    more = False
                    for resource, format in navs.items():
                        for entry, _ in entries(
                            edits, resource, format, request.navigation_section
                        ):
                            if skipped < request.offset:
                                skipped += 1
                                continue
                            if len(matches) == request.limit:
                                more = True
                                break
                            matches.append(entry)
                        if more:
                            break
                    result = QueryResult(
                        navigation=matches,
                        next_offset=request.offset + request.limit if more else None,
                    )
        if sha256 is not None and path_digest(source) != sha256:
            raise EPUBError("STALE_SOURCE", "Source changed during query")
    result.source_sha256 = sha256
    return result


def tool_specs(schema: bool) -> dict[str, object]:
    result: dict[str, object] = {
        "operations": [
            tag
            for model in get_args(Operation)
            for tag in get_args(model.model_fields["operation"].annotation)
        ],
        "implemented_fields": list(get_args(MetadataField)),
        "publication_operations": ["publication.create", "publication.export"],
        "transaction_operations": [
            "transaction.prepare",
            "transaction.commit",
            "transaction.abort",
            "transaction.prune",
            "transaction.recover",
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
    return result
