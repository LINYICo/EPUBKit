from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


MetadataField = Literal[
    "title",
    "creator",
    "description",
    "publisher",
    "subject",
    "rights",
    "contributor",
    "date",
    "language",
    "type",
    "format",
    "source",
    "relation",
    "coverage",
]
SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class MetadataReplace(Contract):
    operation: Literal["metadata.replace"] = "metadata.replace"
    field: MetadataField
    expected: str
    value: Annotated[str, Field(min_length=1, max_length=100_000)]


class MetadataAdd(Contract):
    operation: Literal["metadata.add"]
    field: MetadataField
    expected_count: Annotated[int, Field(ge=0)]
    value: Annotated[str, Field(min_length=1, max_length=100_000)]


class MetadataRemove(Contract):
    operation: Literal["metadata.remove"]
    field: MetadataField
    expected: str


class MetadataNodeEdit(Contract):
    operation: Literal[
        "metadata.node_add", "metadata.node_replace", "metadata.node_remove"
    ]
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=2)
    ]
    expected_sha256: SHA256
    markup: Annotated[str, Field(max_length=100_000)] | None = None
    position: Annotated[int, Field(ge=0)] | None = None


class IdentifierReplace(Contract):
    operation: Literal["metadata.identifier_replace"]
    id: str
    expected: Annotated[str, Field(min_length=1, max_length=100_000)]
    value: Annotated[str, Field(min_length=1, max_length=100_000)]


class CoverReplace(Contract):
    operation: Literal["cover.replace"]
    resource: str
    expected_sha256: SHA256
    image: str
    image_sha256: SHA256


class CoverSet(Contract):
    operation: Literal["cover.set"]
    expected_resource: str | None
    resource: str | None
    expected_sha256: SHA256 | None = None


class TextLocation(Contract):
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    slot: Literal["text", "tail"]


class TextReplace(Contract):
    operation: Literal["content.replace_text"]
    target: TextLocation
    slot_sha256: SHA256
    offset: Annotated[int, Field(ge=0)]
    expected: Annotated[str, Field(min_length=1, max_length=100_000)]
    value: Annotated[str, Field(max_length=100_000)]


class TextRangeReplace(Contract):
    operation: Literal["content.replace_range"]
    across_blocks: bool = False
    resource: str
    container_path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_sha256: SHA256
    start: TextLocation
    start_offset: Annotated[int, Field(ge=0)]
    end: TextLocation
    end_offset: Annotated[int, Field(ge=1)]
    expected: Annotated[str, Field(min_length=1, max_length=100_000)]
    value: Annotated[str, Field(max_length=100_000)]


class SpineReorder(Contract):
    operation: Literal["spine.reorder"]
    expected: Annotated[list[str], Field(min_length=1, max_length=100_000)]
    order: Annotated[list[str], Field(min_length=1, max_length=100_000)]


class NavigationRename(Contract):
    operation: Literal["navigation.rename"]
    section: Literal["toc", "landmarks", "page-list"] = "toc"
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_href: str | None
    expected: Annotated[str, Field(max_length=100_000)]
    value: Annotated[str, Field(min_length=1, max_length=100_000)]


class ResourceRename(Contract):
    operation: Literal["resource.rename"]
    resource: str
    expected_sha256: SHA256
    destination: str
    expected_references: Annotated[int, Field(ge=1, le=100_000)]


class AnchorRename(Contract):
    operation: Literal["content.anchor_rename"]
    resource: str
    expected_sha256: SHA256
    expected_id: Annotated[
        str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)
    ]
    value: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    expected_references: Annotated[int, Field(ge=0, le=100_000)]


class StyleReplace(Contract):
    operation: Literal["style.replace"]
    resource: str
    rule: Annotated[int, Field(ge=0)]
    selector: str
    declaration: Annotated[int, Field(ge=0)]
    property: str
    expected: str
    expected_important: bool
    value: Annotated[str, Field(min_length=1, max_length=100_000)]
    important: bool


class FontSubset(Contract):
    operation: Literal["font.subset"]
    synchronize_unicode_range: bool = False
    expected_references: Annotated[int, Field(ge=0, le=100_000)] | None = None
    resource: str
    expected_sha256: SHA256
    retain_text: Annotated[str, Field(max_length=100_000)] = ""
    license_confirmed: Literal[True]


class ImageTransform(Contract):
    operation: Literal["image.transform"]
    resource: str
    expected_sha256: SHA256
    destination: str
    id: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    format: Literal["png", "jpeg", "webp"]
    width: Annotated[int, Field(ge=1, le=10000)] | None = None
    height: Annotated[int, Field(ge=1, le=10000)] | None = None
    quality: Annotated[int, Field(ge=1, le=100)] | None = None
    allow_lossy: bool = False
    allow_metadata_loss: bool = False


class FontConvert(Contract):
    operation: Literal["font.convert"]
    migrate_references: bool = False
    expected_references: Annotated[int, Field(ge=0, le=100_000)] | None = None
    resource: str
    expected_sha256: SHA256
    destination: str
    id: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    format: Literal["ttf", "otf", "woff", "woff2"]
    license_confirmed: Literal[True]


class FontInstantiate(Contract):
    operation: Literal["font.instantiate"]
    resource: str
    expected_sha256: SHA256
    destination: str
    id: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    coordinates: Annotated[dict[str, float], Field(min_length=1, max_length=64)]
    license_confirmed: Literal[True]


class FontDeobfuscate(Contract):
    operation: Literal["font.deobfuscate"]
    encryption_sha256: SHA256
    fonts: Annotated[dict[str, SHA256], Field(min_length=1, max_length=1000)]
    license_confirmed: Literal[True]


class FontReplace(Contract):
    operation: Literal["font.replace"]
    resource: str
    expected_sha256: SHA256
    font: str
    font_sha256: SHA256
    license_confirmed: Literal[True]


class FontEmbed(Contract):
    operation: Literal["font.embed"]
    resource: str
    id: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    font: str
    font_sha256: SHA256
    format: Literal["ttf", "otf", "woff", "woff2"]
    stylesheet: str
    stylesheet_sha256: SHA256
    family: Annotated[str, Field(min_length=1, max_length=256)]
    weight: Annotated[int, Field(ge=1, le=1000)]
    style: Literal["normal", "italic", "oblique"]
    license_confirmed: Literal[True]


class ChapterAdd(Contract):
    operation: Literal["chapter.add"]
    resource: str
    id: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    title: Annotated[str, Field(min_length=1, max_length=1000)]
    language: Annotated[str, Field(min_length=1, max_length=128)]
    source: str
    sha256: SHA256
    format: Literal["txt", "html", "xhtml", "json"]
    expected_order: Annotated[list[str], Field(min_length=1, max_length=100_000)]
    position: Annotated[int, Field(ge=0)]


class ChapterRemove(Contract):
    operation: Literal["chapter.remove"]
    resource: str
    expected_sha256: SHA256
    expected_order: Annotated[list[str], Field(min_length=1, max_length=100_000)]
    expected_label: str


class ChapterSplit(Contract):
    operation: Literal["chapter.split"]
    resource: str
    expected_sha256: SHA256
    expected_order: Annotated[list[str], Field(min_length=1, max_length=100_000)]
    boundary: Annotated[int, Field(ge=1)]
    migrate_references: bool = False
    destination: str
    id: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    title: Annotated[str, Field(min_length=1, max_length=1000)]


class ChapterMerge(Contract):
    operation: Literal["chapter.merge"]
    resource: str
    expected_sha256: SHA256
    following: str
    following_sha256: SHA256
    expected_order: Annotated[list[str], Field(min_length=2, max_length=100_000)]
    migrate_references: bool = False


class ResourceRemove(Contract):
    operation: Literal["resource.remove_unused"]
    resource: str
    expected_sha256: SHA256


class NodeEdit(Contract):
    scope: Literal["body", "head"] = "body"
    operation: Literal[
        "content.node_add", "content.node_replace", "content.node_remove"
    ]
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_sha256: SHA256
    markup: Annotated[str, Field(max_length=100_000)] | None = None
    position: Annotated[int, Field(ge=0)] | None = None


class NodeTransfer(Contract):
    operation: Literal["content.node_move", "content.node_copy"]
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_sha256: SHA256
    parent_path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    parent_sha256: SHA256
    position: Annotated[int, Field(ge=0)]


class NodeMoveBetween(Contract):
    operation: Literal["content.node_move_between"]
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_sha256: SHA256
    destination: str
    parent_path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    parent_sha256: SHA256
    position: Annotated[int, Field(ge=0)]


class AttributeEdit(Contract):
    scope: Literal["body", "head"] = "body"
    operation: Literal["content.attribute"]
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_sha256: SHA256
    name: Annotated[str, Field(min_length=1, max_length=128)]
    expected: str | None
    value: Annotated[str, Field(max_length=100_000)] | None


RulePath = Annotated[list[Annotated[int, Field(ge=0)]], Field(max_length=32)]


class RuleEdit(Contract):
    operation: Literal["style.rule_add", "style.rule_replace", "style.rule_remove"]
    parent_path: RulePath = Field(default_factory=list)
    resource: str
    path: (
        Annotated[
            list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
        ]
        | None
    ) = None
    expected_sha256: SHA256
    index: Annotated[int, Field(ge=0)]
    css: Annotated[str, Field(min_length=1, max_length=100_000)] | None = None


class DeclarationEdit(Contract):
    operation: Literal[
        "style.declaration_add", "style.declaration_remove", "style.declaration_replace"
    ]
    parent_path: RulePath = Field(default_factory=list)
    resource: str
    path: (
        Annotated[
            list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
        ]
        | None
    ) = None
    expected_sha256: SHA256
    rule: Annotated[int, Field(ge=0)]
    index: Annotated[int, Field(ge=0)]
    css: Annotated[str, Field(min_length=1, max_length=100_000)] | None = None


class StyleCopyBetween(Contract):
    operation: Literal["style.copy_between"]
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_sha256: SHA256
    destination: str
    head_sha256: SHA256
    position: Annotated[int, Field(ge=0)]


class InlineDeclarationEdit(Contract):
    operation: Literal[
        "style.inline_add", "style.inline_replace", "style.inline_remove"
    ]
    resource: str
    path: Annotated[
        list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
    ]
    expected_sha256: SHA256
    index: Annotated[int, Field(ge=0)]
    css: Annotated[str, Field(min_length=1, max_length=100_000)] | None = None


class AssetEdit(Contract):
    operation: Literal["resource.add", "resource.replace", "resource.remove"]
    resource: str
    expected_sha256: SHA256 | None = None
    id: (
        Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
        | None
    ) = None
    media_type: (
        Literal[
            "image/png",
            "image/jpeg",
            "image/gif",
            "image/webp",
            "image/svg+xml",
            "text/css",
        ]
        | None
    ) = None
    source: str | None = None
    sha256: SHA256 | None = None


Operation = (
    MetadataReplace
    | MetadataAdd
    | MetadataRemove
    | MetadataNodeEdit
    | IdentifierReplace
    | CoverReplace
    | CoverSet
    | TextReplace
    | TextRangeReplace
    | SpineReorder
    | NavigationRename
    | ResourceRename
    | AnchorRename
    | StyleReplace
    | FontSubset
    | FontConvert
    | FontInstantiate
    | ImageTransform
    | FontDeobfuscate
    | FontReplace
    | FontEmbed
    | ChapterAdd
    | ChapterRemove
    | ChapterSplit
    | ChapterMerge
    | ResourceRemove
    | NodeEdit
    | NodeTransfer
    | NodeMoveBetween
    | AttributeEdit
    | RuleEdit
    | DeclarationEdit
    | InlineDeclarationEdit
    | StyleCopyBetween
    | AssetEdit
)


class MediaContext(Contract):
    media_type: Literal["screen", "print"] | None = None
    width_px: Annotated[int, Field(ge=1, le=32768)] | None = None
    height_px: Annotated[int, Field(ge=1, le=32768)] | None = None
    color_scheme: Literal["light", "dark"] | None = None


class QueryRequest(Contract):
    source: str
    repairable: bool = False
    kind: Literal[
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
    ] = "content"
    resource: str | None = None
    rule_parent: RulePath = Field(default_factory=list)
    style_property: Annotated[str, Field(min_length=1, max_length=128)] | None = None
    media_context: MediaContext | None = None
    node_scope: Literal["body", "head"] = "body"
    navigation_section: Literal["toc", "landmarks", "page-list", "all"] = "toc"
    selector: Annotated[str, Field(min_length=1, max_length=1000)] | None = None
    xpath: Annotated[str, Field(min_length=1, max_length=512)] | None = None
    path: (
        Annotated[
            list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)
        ]
        | None
    ) = None
    characters: Annotated[str, Field(max_length=10_000)] | None = None
    text: Annotated[str, Field(min_length=1, max_length=1000)] | None = None
    offset: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 20
    include_digest: bool = False
    byte_offset: Annotated[int, Field(ge=0)] = 0
    byte_limit: Annotated[int, Field(ge=1, le=65536)] = 65536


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
    effective_value: str | None = None


class CascadeInfo(Contract):
    property: str
    inherited: bool
    status: Literal["authored_candidate", "partial", "unspecified"]
    winner: CascadeCandidate | None = None
    media_context: MediaContext | None = None
    layer_order: list[str] = Field(default_factory=list)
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


class FontFaceMatch(Contract):
    weight: Literal["match", "mismatch", "unknown"]
    style: Literal["match", "mismatch", "unknown"]
    width: Literal["match", "mismatch", "unknown"]
    status: Literal["match", "mismatch", "unknown"]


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
    descriptor_match: FontFaceMatch | None = None
    nearest_rank: int | None = None


class FontFallbackSource(Contract):
    resource: str
    stylesheet: str
    path: list[int] | None = None
    rule_path: list[int]
    characters: list[str] = Field(default_factory=list)


class FontFallbackCandidate(Contract):
    family: str
    status: Literal["candidate", "partial", "unresolved"]
    best_faces: int = 0
    covered_characters: int = 0
    newly_covered: list[str] = Field(default_factory=list)
    source_order: Literal["single", "composite", "ambiguous", "unresolved"] = (
        "unresolved"
    )
    sources: list[FontFallbackSource] = Field(default_factory=list)


class FontUsageInfo(Contract):
    families: list[str] = Field(default_factory=list)
    sample_source: Literal["provided", "direct_text"]
    character_count: int
    matching_faces: int
    status: Literal["candidate", "partial", "unspecified"]
    requested_weight: float | None = None
    requested_style: str | None = None
    requested_width: float | None = None
    descriptor_matching_faces: int = 0
    family_coverage: list[FontFamilyCoverage] = Field(default_factory=list)
    combined_covered_characters: int = 0
    combined_missing_characters: list[str] = Field(default_factory=list)
    coverage_scope: Literal["all_faces", "page"] = "page"
    fallback_status: Literal["candidate", "partial", "unavailable"] = "unavailable"
    fallback_candidates: list[FontFallbackCandidate] = Field(default_factory=list)
    fallback_missing_characters: list[str] = Field(default_factory=list)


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
    instantiate_supported: bool = False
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


class EditRequest(Contract):
    source: str
    output: str
    source_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    operations: Annotated[list[Operation], Field(max_length=1000)]
    overwrite_source: bool = False
    allow_existing_errors: bool = False
    repair_mimetype: bool = True


class Viewport(Contract):
    width: Annotated[int, Field(ge=1, le=32768)]
    height: Annotated[int, Field(ge=1, le=32768)]


class TextBlock(Contract):
    tag: Literal["p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "blockquote"]
    text: Annotated[str, Field(max_length=100_000)]


class ChapterJSON(Contract):
    blocks: Annotated[list[TextBlock], Field(min_length=1, max_length=100_000)]


class CreateChapter(Contract):
    title: Annotated[str, Field(min_length=1, max_length=1000)]
    source: str
    sha256: SHA256
    format: Literal["txt", "xhtml", "html", "json"]
    nav_depth: Annotated[int, Field(ge=0, le=32)] = 0
    viewport: Viewport | None = None
    filename: (
        Annotated[
            str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.xhtml$", max_length=128)
        ]
        | None
    ) = None


class CreateImage(Contract):
    source: str
    sha256: SHA256
    filename: Annotated[
        str,
        Field(
            pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.(png|jpg|jpeg|gif|webp)$",
            max_length=128,
        ),
    ]


class CreateStylesheet(Contract):
    source: str
    sha256: SHA256
    filename: Annotated[
        str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.css$", max_length=128)
    ]


class CreateCover(Contract):
    filename: str
    title: Annotated[str, Field(min_length=1, max_length=1000)]
    alt: Annotated[str, Field(max_length=1000)]
    viewport: Viewport | None = None


class CreateRequest(Contract):
    operation: Literal["publication.create"]
    layout: Literal["reflowable", "pre-paginated"] = "reflowable"
    output: str
    title: Annotated[str, Field(min_length=1, max_length=1000)]
    language: Annotated[str, Field(min_length=1, max_length=128)]
    identifier: Annotated[str, Field(min_length=1, max_length=1000)] | None = None
    creators: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=1000)]],
        Field(max_length=100),
    ] = Field(default_factory=list)
    chapters: Annotated[list[CreateChapter], Field(min_length=1, max_length=1000)]
    images: Annotated[list[CreateImage], Field(max_length=1000)] = Field(
        default_factory=list
    )
    cover: CreateCover | None = None
    stylesheets: Annotated[list[CreateStylesheet], Field(max_length=1000)] = Field(
        default_factory=list
    )


class ExportRequest(Contract):
    operation: Literal["publication.export"]
    source: str
    source_sha256: SHA256
    output: str
    format: Literal["txt", "html", "xhtml", "json"]
    resource: str | None = None


class ExportResult(Contract):
    path: str
    format: Literal["txt", "html", "xhtml", "json"]
    source_sha256: SHA256
    output_sha256: SHA256
    resources: list[str]
    losses: list[str]
    published: Literal[True] = True
    durability_issue: str | None = None


class Change(Contract):
    field: str
    before: str | None
    after: str | None
    resource: str | None = None
    target: TextLocation | None = None
    offset: int | None = None
    path: list[int] | None = None
    reference_count: int | None = None
    rule: int | None = None
    declaration: int | None = None
    before_bytes: int | None = None
    after_bytes: int | None = None
    losses: list[str] = Field(default_factory=list)


class CoverInfo(Contract):
    resource: str
    media_type: str
    sha256: str | None = None


class Inspection(Contract):
    version: str
    package: str
    metadata: dict[str, list[str]]
    sha256: str | None = None
    protected: bool
    cover: CoverInfo | None = None
    cover_issue: str | None = None
    container_issue: str | None = None


class PreviewInfo(Contract):
    token: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    manifest_sha256: SHA256
    candidate_sha256: SHA256
    plan_sha256: SHA256
    expires_at: int
    candidate: str


class EditResult(Contract):
    target_standard: Literal["EPUB 3.3"] = "EPUB 3.3"
    path: str
    changed: bool
    version: str
    changes: list[Change]
    validated: bool
    validation: dict[str, object] | None = None
    preview: PreviewInfo | None = None
    cleanup_issue: str | None = None
    published: bool = False
    output_sha256: SHA256 | None = None


class PreviewPrepare(Contract):
    operation: Literal["transaction.prepare"]
    plan: EditRequest | CreateRequest


class PreviewAction(Contract):
    operation: Literal["transaction.commit", "transaction.abort", "transaction.prune"]
    output: str
    token: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    manifest_sha256: SHA256


class PreviewRecover(Contract):
    operation: Literal["transaction.recover"]
    output: str
    candidate_sha256: SHA256


class InputFingerprint(Contract):
    path: str
    sha256: SHA256


class PreviewManifest(Contract):
    token: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    plan_sha256: SHA256
    candidate_sha256: SHA256
    expires_at: int
    inputs: list[InputFingerprint]
    result: EditResult
    overwrite_sha256: SHA256 | None = None
    baseline_source: str | None = None


class EPUBError(Exception):
    def __init__(
        self, code: str, message: str, details: dict[str, object] | None = None
    ):
        super().__init__(message)
        self.code = code
        self.details = details
