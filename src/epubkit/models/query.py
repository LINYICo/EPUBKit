from collections.abc import Callable, Iterable
from typing import Annotated, Literal, get_args

from pydantic import Field, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema

from epubkit.models.base import (
    SHA256,
    Contract,
    EPUBError,
    NavigationPath,
    NonNegativeInt,
    ShortText,
    TitleText,
    field_constraints,
    require_schema_fields,
)
from epubkit.models.edit import (
    AssetEdit,
    AttributeEdit,
    DeclarationEdit,
    IdentifierReplace,
    InlineDeclarationEdit,
    MetadataAdd,
    MetadataNodeEdit,
    MetadataRemove,
    MetadataReplace,
    NavigationRename,
    NavigationTreeEdit,
    NodeEdit,
    NodeMoveBetween,
    NodeTransfer,
    PackageAttribute,
    ResourceRemove,
    ResourceRename,
    RuleEdit,
    RulePath,
    SpineReorder,
    StyleReplace,
    TextLocation,
    TextRangeReplace,
    TextReplace,
)


class MediaContext(Contract):
    media_type: Literal["screen", "print"] | None = None


QueryKind = Literal[
    "content",
    "spine",
    "navigation",
    "resources",
    "references",
    "styles",
    "style_inventory",
    "style_cascade",
    "style_dependencies",
    "selector",
    "fonts",
    "font_usage",
    "font_references",
    "unused",
    "nodes",
    "rules",
    "bytes",
    "metadata",
    "package",
]

CASCADE_INHERITED_PROPERTIES = {
    "color",
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "font-width",
    "line-height",
    "text-align",
    "text-indent",
    "letter-spacing",
    "word-spacing",
}
CASCADE_PROPERTIES = CASCADE_INHERITED_PROPERTIES | {"background-color", "display"}
CASCADE_PROPERTY_PATTERN = (
    "^(?:"
    + "|".join(
        "".join(f"[{char}{char.upper()}]" if char.isalpha() else char for char in name)
        for name in sorted(CASCADE_PROPERTIES | {"font-stretch"})
    )
    + ")$"
)

QUERY_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "bytes": ("resource",),
    "nodes": ("resource",),
    "rules": ("resource",),
    "selector": ("selector",),
    "style_cascade": ("resource", "path", "style_property"),
    "style_dependencies": ("resource",),
    "font_usage": ("resource", "path"),
}

QUERY_FIELDS = (
    (
        "count_only",
        ("references",),
        False,
        "Count-only requires a reference query without offset",
    ),
    ("byte_offset", ("bytes",), 0, "Byte ranges are only supported by byte queries"),
    ("byte_limit", ("bytes",), 65536, "Byte ranges are only supported by byte queries"),
    ("xpath", ("nodes",), None, "XPath requires a node query without path"),
    (
        "include_markup",
        ("nodes", "metadata", "package"),
        True,
        "Markup selection requires a node, metadata or package query",
    ),
    (
        "path",
        (
            "nodes",
            "metadata",
            "package",
            "style_cascade",
            "rules",
            "style_dependencies",
            "font_usage",
        ),
        None,
        "Path requires a node, metadata, style or font usage query",
    ),
    ("style_property", ("style_cascade",), None, "Property requires a cascade query"),
    (
        "media_context",
        ("style_cascade", "font_usage"),
        None,
        "Media requires a cascade or font usage query",
    ),
    ("node_scope", ("nodes",), "body", "Node scope requires node query"),
    ("rule_parent", ("rules",), [], "Rule parent requires rules query"),
    (
        "navigation_section",
        ("navigation",),
        "toc",
        "Navigation section requires navigation query",
    ),
    (
        "characters",
        ("fonts", "font_usage"),
        None,
        "Characters are only supported by font queries",
    ),
    (
        "selector",
        ("styles", "style_inventory", "style_dependencies", "selector"),
        None,
        "Selector is only supported by style queries",
    ),
    ("text", ("content",), None, "Text is only supported by content queries"),
    (
        "resource",
        tuple(kind for kind in get_args(QueryKind) if kind != "spine"),
        None,
        "Spine queries do not accept a resource filter",
    ),
)


class QueryOptions(Contract):
    kind: QueryKind = "content"
    resource: str | None = None
    rule_parent: RulePath = Field(default_factory=list)
    style_property: ShortText | None = None
    media_context: MediaContext | None = None
    node_scope: Literal["body", "head"] = "body"
    navigation_section: Literal["toc", "landmarks", "page-list", "all"] = "toc"
    selector: TitleText | None = None
    xpath: Annotated[str, Field(min_length=1, max_length=512)] | None = None
    path: NavigationPath | None = None
    characters: Annotated[str, Field(max_length=10_000)] | None = None
    text: TitleText | None = None
    offset: NonNegativeInt = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 20
    include_digest: bool = False
    include_markup: bool = Field(
        default=True, description="Include bounded serialized node markup."
    )
    count_only: bool = Field(
        default=False,
        description="Reference count without rows; usable only with complete coverage.",
    )
    byte_offset: NonNegativeInt = 0
    byte_limit: Annotated[int, Field(ge=1, le=65536)] = 65536

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        schema = handler.resolve_ref_schema(handler(core_schema))
        schema["allOf"] = (
            [
                {
                    "if": {
                        "properties": {"kind": {"enum": list(kinds)}},
                        **({"required": ["kind"]} if "content" not in kinds else {}),
                    },
                    "else": {"properties": {name: {"const": default}}},
                }
                for name, kinds, default, _ in QUERY_FIELDS
            ]
            + [
                {
                    "if": {
                        "properties": {"kind": {"const": kind}},
                        "required": ["kind"],
                    },
                    "then": field_constraints((required, ())),
                }
                for kind, required in QUERY_REQUIRED_FIELDS.items()
            ]
            + [
                {
                    "if": {
                        "properties": {"count_only": {"const": True}},
                        "required": ["count_only"],
                    },
                    "then": {"properties": {"offset": {"const": 0}}},
                },
                {
                    "if": {
                        "properties": {"path": {"const": []}},
                        "required": ["path"],
                    },
                    "then": {
                        "properties": {"kind": {"const": "package"}},
                        "required": ["kind"],
                    },
                },
                {
                    "if": {
                        "properties": {"xpath": {"type": "string"}},
                        "required": ["xpath"],
                    },
                    "then": {"properties": {"path": {"type": "null"}}},
                },
            ]
        )
        schema["properties"]["style_property"]["pattern"] = CASCADE_PROPERTY_PATTERN
        return schema


def recovery_queries(operation: Contract) -> list[QueryOptions]:
    if isinstance(operation, TextReplace):
        target = operation.target
        queries = [
            QueryOptions(kind="nodes", resource=target.resource, path=target.path)
        ]
        if 0 < len(operation.expected) <= 1000:
            queries.append(
                QueryOptions(
                    kind="content", resource=target.resource, text=operation.expected
                )
            )
        return queries
    if isinstance(operation, TextRangeReplace):
        return [
            QueryOptions(
                kind="nodes",
                resource=operation.resource,
                path=operation.container_path,
            )
        ]
    if isinstance(operation, (NodeEdit, AttributeEdit, InlineDeclarationEdit)):
        return [
            QueryOptions(
                kind="nodes",
                resource=operation.resource,
                path=operation.path,
                node_scope=(
                    operation.scope
                    if isinstance(operation, (NodeEdit, AttributeEdit))
                    else "body"
                ),
            )
        ]
    if isinstance(operation, (NodeTransfer, NodeMoveBetween)):
        return [
            QueryOptions(
                kind="nodes", resource=operation.resource, path=operation.path
            ),
            QueryOptions(
                kind="nodes",
                resource=(
                    operation.destination
                    if isinstance(operation, NodeMoveBetween)
                    else operation.resource
                ),
                path=operation.parent_path,
            ),
        ]
    if isinstance(operation, (RuleEdit, DeclarationEdit)):
        return [
            QueryOptions(
                kind="rules",
                resource=operation.resource,
                path=operation.path,
                rule_parent=operation.parent_path,
            )
        ]
    if isinstance(operation, StyleReplace):
        return [
            QueryOptions(
                kind="styles",
                resource=operation.resource,
                selector=(
                    operation.selector if 0 < len(operation.selector) <= 1000 else None
                ),
            )
        ]
    if isinstance(operation, MetadataNodeEdit):
        return [QueryOptions(kind="metadata", path=operation.path)]
    if isinstance(
        operation, (MetadataAdd, MetadataRemove, MetadataReplace, IdentifierReplace)
    ):
        return [QueryOptions(kind="metadata")]
    if isinstance(operation, (NavigationRename, NavigationTreeEdit)):
        return [
            QueryOptions(
                kind="navigation",
                resource=operation.resource,
                navigation_section=operation.section,
            )
        ]
    if isinstance(operation, (AssetEdit, ResourceRemove, ResourceRename)):
        return [
            QueryOptions(
                kind="resources", resource=operation.resource, include_digest=True
            ),
            QueryOptions(kind="references", resource=operation.resource),
        ]
    if isinstance(operation, PackageAttribute):
        return [QueryOptions(kind="package", path=operation.path)]
    if isinstance(operation, SpineReorder):
        return [QueryOptions(kind="spine")]
    return []


def operation_error(
    exc: EPUBError, index: int, operation: Contract, *, draft: bool = False
) -> None:
    data = operation.model_dump()
    target = {
        name: value
        for name, value in data.items()
        if name
        in {
            "resource",
            "path",
            "target",
            "field",
            "id",
            "rule",
            "index",
            "declaration",
            "container_path",
            "destination",
            "parent_path",
            "section",
            "offset",
            "idref",
            "name",
        }
    }
    expected = {
        name: value
        for name, value in data.items()
        if name.startswith("expected")
        or name in {"slot_sha256", "parent_sha256", "navigation_sha256"}
    }
    recovery: dict[str, object] = {}
    if exc.code == "STALE_TARGET":
        queries = recovery_queries(operation)
        if queries:
            recovery["recovery"] = {
                "action": "review_and_requery",
                "source_kind": "draft" if draft else "epub",
                "prefix_count": index,
                "queries": [query.model_dump(exclude_unset=True) for query in queries],
            }
    expected_key = (
        "target_expected" if "expected" in (exc.details or {}) else "expected"
    )
    exc.details = {
        "operation_index": index,
        "operation": data.get("operation"),
        "target": target,
        expected_key: expected,
        **recovery,
        **(exc.details or {}),
    }


class QueryRequest(QueryOptions):
    source: str
    repairable: bool = False


class BatchQuery(Contract):
    operation: Literal["query.batch"]
    source: str
    repairable: bool = False
    source_sha256: SHA256 | None = None
    queries: Annotated[list[QueryOptions], Field(min_length=1, max_length=20)]


class DocumentInfo(Contract):
    id: str
    resource: str


class ResourceInfo(Contract):
    id: str
    href: str
    media_type: str
    resource: str | None = None
    issue: str | None = None
    sha256: SHA256 | None = None
    properties: list[str] = Field(default_factory=list)


class SpineEntry(Contract):
    idref: str
    resource: str | None
    linear: bool
    properties: list[str] = Field(default_factory=list)


class NavigationEntry(Contract):
    resource: str
    format: Literal["nav", "ncx"]
    section: Literal["toc", "landmarks", "page-list"] = "toc"
    path: list[int]
    depth: int
    label: str
    href: str | None
    editable: bool
    section_sha256: SHA256 | None = None


class ReferenceInfo(Contract):
    source: str
    attribute: str
    href: str
    target: str | None
    fragment: str | None = None
    status: Literal["local", "external", "missing", "unsupported"]


class StyleDeclaration(Contract):
    resource: str
    rule: int
    selector: str
    declaration: int
    property: str
    value: str
    important: bool


class StyleInventoryEntry(Contract):
    resource: str
    origin: Literal["external", "embedded", "inline"]
    path: list[int] | None = None
    rule_path: list[int] = Field(default_factory=list)
    selector: str | None = None
    conditions: list[str] = Field(default_factory=list)
    index: int
    property: str
    value: str
    important: bool
    expected_sha256: SHA256


class CascadeCandidate(Contract):
    declaration: StyleInventoryEntry
    matched_path: list[int]
    specificity: tuple[int, int, int, int]
    source_order: int
    inheritance_depth: int
    layer: str | None = None
    precedence_unknown: bool = False
    variable_dependencies: list[str] = Field(default_factory=list)


class CascadeInfo(Contract):
    property: str
    inherited: bool
    status: Literal["authored_candidate", "partial", "unspecified"]
    winner: CascadeCandidate | None = None
    media_context: MediaContext | None = None
    resolved_value: str | None = None


class SelectorMatch(Contract):
    resource: str
    path: list[int]
    tag: str
    id: str | None = None
    classes: list[str] = Field(default_factory=list)


class FontFaceCoverage(Contract):
    resource: str
    covered_characters: int
    missing_characters: list[str] = Field(default_factory=list)


class FontReferenceInfo(Contract):
    resource: str
    sha256: SHA256
    status: Literal["referenced", "unreferenced", "partial"]
    reference_count: int
    package_id_reference: bool
    removable_candidate: bool


class FontFamilyCoverage(Contract):
    family: str
    covered_characters: int
    missing_characters: list[str] = Field(default_factory=list)


class FontFaceInfo(Contract):
    resource: str
    path: list[int] | None = None
    rule_path: list[int]
    family: str
    descriptors: dict[str, str]
    font_resources: list[str] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    unicode_ranges: list[tuple[int, int]] | None = None
    eligible_characters: int | None = None
    excluded_characters: list[str] = Field(default_factory=list)
    coverage: list[FontFaceCoverage] = Field(default_factory=list)


class FontUsageInfo(Contract):
    families: list[str] = Field(default_factory=list)
    sample_source: Literal["provided", "direct_text"]
    character_count: int
    matching_faces: int
    status: Literal["candidate", "partial", "unspecified"]
    family_coverage: list[FontFamilyCoverage] = Field(default_factory=list)
    combined_covered_characters: int = 0
    combined_missing_characters: list[str] = Field(default_factory=list)
    coverage_scope: Literal["all_faces", "page"] = "page"


class FontAxisInfo(Contract):
    tag: str
    name: str | None = None
    minimum: float
    default: float
    maximum: float
    hidden: bool


class FontInstanceInfo(Contract):
    name: str | None = None
    postscript_name: str | None = None
    coordinates: dict[str, float]


class FontInfo(Contract):
    resource: str
    media_type: str
    sha256: SHA256
    size: int
    format: str
    family: str | None = None
    subfamily: str | None = None
    postscript_name: str | None = None
    license_description: str | None = None
    license_url: str | None = None
    fs_type: int | None = None
    weight: int | None = None
    width_class: int | None = None
    italic: bool | None = None
    oblique: bool | None = None
    glyphs: int
    mapped_characters: int
    variable: bool
    outline: Literal["truetype", "cff", "cff2", "unknown"] = "unknown"
    axes: list[FontAxisInfo] = Field(default_factory=list)
    instances: list[FontInstanceInfo] = Field(default_factory=list)
    missing_characters: list[str] = Field(default_factory=list)
    covered_characters: int | None = None
    subset_supported: bool
    obfuscation: Literal["idpf"] | None = None


class NodeInfo(Contract):
    resource: str
    path: list[int]
    tag: str
    sha256: SHA256
    children: int
    markup: str | None = None


class RuleInfo(Contract):
    resource: str
    path: (
        Annotated[
            list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
        ]
        | None
    ) = None
    parent_path: RulePath = Field(default_factory=list)
    index: int
    type: str
    css: str | None = None
    stylesheet_sha256: SHA256


class StyleDependency(Contract):
    resource: str
    path: list[int] | None = None
    rule_path: list[int]
    selector: str
    conditions: list[str] = Field(default_factory=list)
    expected_sha256: SHA256
    status: Literal["matched", "unmatched", "partial", "unlinked"]
    documents: list[str] = Field(default_factory=list)
    match_count: int
    examples: list[SelectorMatch] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)


class TextMatch(Contract):
    target: TextLocation
    slot_sha256: SHA256
    offset: int
    expected: str
    context: str


class ResourceBytes(Contract):
    resource: str
    size: int
    offset: int
    data_base64: str
    next_byte_offset: int | None = None
    sha256: SHA256 | None = None


class QueryResult(Contract):
    encryption_sha256: SHA256 | None = None
    source_sha256: str | None = None
    documents: list[DocumentInfo] = Field(default_factory=list)
    matches: list[TextMatch] = Field(default_factory=list)
    resources: list[ResourceInfo] = Field(default_factory=list)
    spine: list[SpineEntry] = Field(default_factory=list)
    navigation: list[NavigationEntry] = Field(default_factory=list)
    references: list[ReferenceInfo] = Field(default_factory=list)
    styles: list[StyleDeclaration] = Field(default_factory=list)
    style_inventory: list[StyleInventoryEntry] = Field(default_factory=list)
    style_dependencies: list[StyleDependency] = Field(default_factory=list)
    cascade: CascadeInfo | None = None
    cascade_candidates: list[CascadeCandidate] = Field(default_factory=list)
    fonts: list[FontInfo] = Field(default_factory=list)
    font_faces: list[FontFaceInfo] = Field(default_factory=list)
    font_references: list[FontReferenceInfo] = Field(default_factory=list)
    font_usage: FontUsageInfo | None = None
    selector_matches: list[SelectorMatch] = Field(default_factory=list)
    bytes: ResourceBytes | None = None
    nodes: list[NodeInfo] = Field(default_factory=list)
    rules: list[RuleInfo] = Field(default_factory=list)
    stylesheet_sha256: SHA256 | None = None
    issues: list[str] = Field(default_factory=list)
    next_offset: int | None = None
    total: int | None = None
    coverage_complete: bool | None = Field(
        default=None, description="False means the reference count is partial."
    )

    def compact_dump(self) -> dict[str, object]:
        populated = {
            name
            for name in type(self).model_fields
            if getattr(self, name) is not None and getattr(self, name) != []
        }
        return self.model_dump(
            include=self.model_fields_set | populated | {"issues", "next_offset"}
        )


def page_slice[T](items: list[T], request: QueryOptions) -> tuple[list[T], int | None]:
    end = request.offset + request.limit
    return items[request.offset : end], end if end < len(items) else None


def page_items[T, R](
    items: Iterable[T], request: QueryOptions, project: Callable[[T], R]
) -> tuple[list[R], int | None]:
    page = []
    end = request.offset + request.limit
    for index, item in enumerate(items):
        if index >= end:
            return page, end
        if index >= request.offset:
            page.append(project(item))
    return page, None


def validate_query(request: QueryOptions) -> None:
    for name, kinds, default, message in QUERY_FIELDS:
        if request.kind not in kinds and getattr(request, name) != default:
            raise EPUBError("INVALID_QUERY", message)
    for name in QUERY_REQUIRED_FIELDS.get(request.kind, ()):
        if getattr(request, name) is None:
            raise EPUBError("INVALID_QUERY", f"{request.kind} query requires {name}")
    if request.count_only and request.offset != 0:
        raise EPUBError(
            "INVALID_QUERY", "Count-only requires a reference query without offset"
        )
    if request.path == [] and request.kind != "package":
        raise EPUBError("INVALID_QUERY", "Empty path selects the package root only")
    if request.xpath is not None and request.path is not None:
        raise EPUBError("INVALID_QUERY", "XPath requires a node query without path")


def query_schema(kind: str) -> JsonSchemaValue:
    if kind not in get_args(QueryKind):
        raise EPUBError("INVALID_QUERY", "Unknown query kind")
    schema = QueryRequest.model_json_schema()
    field = schema["properties"]["kind"]
    field.pop("enum", None)
    field["const"] = kind
    if kind != "content":
        field.pop("default", None)
        schema["required"].append("kind")
    for name, kinds, default, _ in QUERY_FIELDS:
        if kind not in kinds:
            schema["properties"][name] = {"const": default, "default": default}
    require_schema_fields(schema, QUERY_REQUIRED_FIELDS.get(kind, ()))
    schema["allOf"] = schema["allOf"][len(QUERY_FIELDS) + len(QUERY_REQUIRED_FIELDS) :]
    return schema
