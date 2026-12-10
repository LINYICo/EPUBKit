from typing import Annotated, ClassVar, Literal

from pydantic import ConfigDict, Field

from epubkit.models.base import (
    SHA256,
    ConditionalOperation,
    Contract,
    FieldPolicy,
    MetadataField,
)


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


class MetadataNodeEdit(ConditionalOperation):
    field_error = "INVALID_METADATA"
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "metadata.node_add": (("markup", "position"), ()),
        "metadata.node_replace": (("markup",), ("position",)),
        "metadata.node_remove": ((), ("markup", "position")),
    }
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
    destination: str | None = None
    id: (
        Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
        | None
    ) = None
    media_type: (
        Literal["image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"]
        | None
    ) = None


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


class StagedTextDigest(Contract):
    operation_index: Annotated[int, Field(ge=0, lt=1000)]


class TextReplace(Contract):
    operation: Literal["content.replace_text"]
    target: TextLocation
    slot_sha256: SHA256 | StagedTextDigest = Field(
        description="Complete current text/tail digest or earlier same-slot operation index."
    )
    offset: Annotated[int, Field(ge=0)]
    expected: Annotated[str, Field(min_length=1, max_length=100_000)]
    value: Annotated[str, Field(max_length=100_000)]


class TextRangeReplace(Contract):
    operation: Literal["content.replace_range"]
    across_blocks: bool = False
    nested_blocks: bool = False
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
    model_config = ConfigDict(
        json_schema_extra={
            "if": {
                "properties": {"synchronize_unicode_range": {"const": True}},
                "required": ["synchronize_unicode_range"],
            },
            "then": {
                "required": ["expected_references"],
                "properties": {"expected_references": {"type": "integer"}},
            },
            "else": {"properties": {"expected_references": {"type": "null"}}},
        }
    )
    operation: Literal["font.subset"]
    synchronize_unicode_range: bool = False
    expected_references: Annotated[int, Field(ge=0, le=100_000)] | None = None
    resource: str
    expected_sha256: SHA256
    retain_text: Annotated[str, Field(max_length=100_000)] = ""
    license_confirmed: Literal[True]


class ImageTransform(Contract):
    model_config = ConfigDict(
        json_schema_extra={
            "if": {
                "properties": {"width": {"type": "integer"}},
                "required": ["width"],
            },
            "then": {
                "required": ["height"],
                "properties": {"height": {"type": "integer"}},
            },
            "else": {"properties": {"height": {"type": "null"}}},
        }
    )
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
    model_config = ConfigDict(
        json_schema_extra={
            "if": {
                "properties": {"migrate_references": {"const": True}},
                "required": ["migrate_references"],
            },
            "then": {
                "required": ["expected_references"],
                "properties": {"expected_references": {"type": "integer"}},
            },
            "else": {"properties": {"expected_references": {"type": "null"}}},
        }
    )
    operation: Literal["font.convert"]
    migrate_references: bool = False
    expected_references: Annotated[int, Field(ge=0, le=100_000)] | None = None
    resource: str
    expected_sha256: SHA256
    destination: str
    id: Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
    format: Literal["ttf", "otf", "woff", "woff2"]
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
    navigation_sha256: SHA256 | None = None


class ChapterRemove(Contract):
    operation: Literal["chapter.remove"]
    resource: str
    expected_sha256: SHA256
    expected_order: Annotated[list[str], Field(min_length=1, max_length=100_000)]
    expected_label: str
    navigation_sha256: SHA256 | None = None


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


class NodeEdit(ConditionalOperation):
    field_error = "INVALID_NODE"
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "content.node_add": (("markup", "position"), ()),
        "content.node_replace": (("markup",), ("position",)),
        "content.node_remove": ((), ("markup", "position")),
    }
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
    operation: Literal["content.node_move_between", "content.node_copy_between"]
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


class RuleEdit(ConditionalOperation):
    field_error = "INVALID_CSS"
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "style.rule_add": (("css",), ()),
        "style.rule_replace": (("css",), ()),
        "style.rule_remove": ((), ("css",)),
    }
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


class DeclarationEdit(ConditionalOperation):
    field_error = "INVALID_CSS"
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "style.declaration_add": (("css",), ()),
        "style.declaration_replace": (("css",), ()),
        "style.declaration_remove": ((), ("css",)),
    }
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


class InlineDeclarationEdit(ConditionalOperation):
    field_error = "INVALID_CSS"
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "style.inline_add": (("css",), ()),
        "style.inline_replace": (("css",), ()),
        "style.inline_remove": ((), ("css",)),
    }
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


class AssetEdit(ConditionalOperation):
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "resource.add": (
            ("id", "media_type", "source", "sha256"),
            ("expected_sha256",),
        ),
        "resource.replace": (
            ("expected_sha256", "source", "sha256"),
            ("id", "media_type"),
        ),
        "resource.remove": (
            ("expected_sha256",),
            ("id", "media_type", "source", "sha256"),
        ),
    }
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


class PackageAttribute(Contract):
    operation: Literal["package.attribute"]
    path: Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=3)]
    expected_sha256: SHA256
    name: Literal[
        "prefix",
        "dir",
        "{http://www.w3.org/XML/1998/namespace}lang",
        "properties",
        "fallback",
        "media-overlay",
        "linear",
        "page-progression-direction",
    ]
    expected: str | None
    value: Annotated[str, Field(max_length=100_000)] | None


class SpineItemEdit(ConditionalOperation):
    field_error = "INVALID_SPINE"
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "spine.item_add": (("position",), ()),
        "spine.item_remove": ((), ("position", "linear", "properties")),
    }
    operation: Literal["spine.item_add", "spine.item_remove"]
    expected_sha256: SHA256
    idref: Annotated[str, Field(min_length=1, max_length=128)]
    position: Annotated[int, Field(ge=0)] | None = None
    linear: Literal["yes", "no"] | None = None
    properties: Annotated[str, Field(max_length=1000)] | None = None


class NavigationTreeEdit(ConditionalOperation):
    field_policies: ClassVar[dict[str, FieldPolicy]] = {
        "navigation.node_add": (("label", "href", "position"), ("path",)),
        "navigation.node_remove": (
            ("path",),
            ("label", "href", "position", "parent_path"),
        ),
        "navigation.node_move": (("path", "position"), ("label", "href")),
        "navigation.target_replace": (
            ("path", "href"),
            ("label", "position", "parent_path"),
        ),
    }
    operation: Literal[
        "navigation.node_add",
        "navigation.node_remove",
        "navigation.node_move",
        "navigation.target_replace",
    ]
    resource: str
    section: Literal["toc", "landmarks", "page-list"] = "toc"
    expected_sha256: SHA256
    path: Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=128)] | None = (
        None
    )
    parent_path: (
        Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=128)] | None
    ) = None
    position: Annotated[int, Field(ge=0)] | None = None
    label: Annotated[str, Field(min_length=1, max_length=1000)] | None = None
    href: Annotated[str, Field(min_length=1, max_length=4096)] | None = None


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
    | PackageAttribute
    | SpineItemEdit
    | NavigationTreeEdit
)


class EditRequestFields(Contract):
    source: str
    output: str
    source_sha256: SHA256 = Field(description="SHA-256 of the entire original EPUB.")
    overwrite_source: bool = Field(
        default=False,
        description="Requires explicit authorization to replace the source.",
    )
    allow_existing_errors: bool = Field(
        default=False,
        description="Requires approval to preserve eligible unchanged baseline errors.",
    )
    repair_mimetype: bool = True


class EditRequest(EditRequestFields):
    operations: Annotated[list[Operation], Field(max_length=1000)]
