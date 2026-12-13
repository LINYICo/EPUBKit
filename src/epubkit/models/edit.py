from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from epubkit.models import base
from epubkit.models.base import SHA256, Contract

XMLID = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_.-]*$", max_length=128)]
NonEmptyOrder = Annotated[list[str], Field(min_length=1, max_length=100_000)]
ReferenceCount = Annotated[int, Field(ge=0, le=100_000)]
ElementPath = Annotated[list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=128)]


def edit_fields(
    prefix: str, payload: str, position: tuple[str, ...] = ()
) -> frozendict[str, base.FieldPolicy]:
    return frozendict(
        {
            prefix + "_add": ((payload, *position), ()),
            prefix + "_replace": ((payload,), position),
            prefix + "_remove": ((), (payload, *position)),
        }
    )


class MetadataReplace(Contract):
    operation: Literal["metadata.replace"] = "metadata.replace"
    field: base.MetadataField
    expected: str
    value: base.NonEmptyText


class MetadataAdd(Contract):
    operation: Literal["metadata.add"]
    field: base.MetadataField
    expected_count: base.NonNegativeInt
    value: base.NonEmptyText


class MetadataRemove(Contract):
    operation: Literal["metadata.remove"]
    field: base.MetadataField
    expected: str


class MetadataNodeEdit(base.ConditionalOperation):
    field_error = "INVALID_METADATA"
    field_policies = edit_fields("metadata.node", "markup", ("position",))
    operation: Literal["metadata.node_add", "metadata.node_replace", "metadata.node_remove"]
    path: Annotated[list[Annotated[int, Field(ge=1)]], Field(min_length=1, max_length=2)]
    expected_sha256: SHA256
    markup: base.BoundedText | None = None
    position: base.NonNegativeInt | None = None


class IdentifierReplace(Contract):
    operation: Literal["metadata.identifier_replace"]
    id: str
    expected: base.NonEmptyText
    value: base.NonEmptyText


class CoverReplace(Contract):
    operation: Literal["cover.replace"]
    resource: str
    expected_sha256: SHA256
    image: str
    image_sha256: SHA256
    destination: str | None = None
    id: XMLID | None = None
    media_type: (
        Literal["image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml"] | None
    ) = None


class CoverSet(Contract):
    operation: Literal["cover.set"]
    expected_resource: str | None
    resource: str | None
    expected_sha256: SHA256 | None = None


class TextLocation(Contract):
    resource: str
    path: ElementPath
    slot: Literal["text", "tail"]


class StagedTextDigest(Contract):
    operation_index: Annotated[int, Field(ge=0, lt=1000)]


class TextReplace(Contract):
    operation: Literal["content.replace_text"]
    target: TextLocation
    slot_sha256: SHA256 | StagedTextDigest = Field(
        description="Complete current text/tail digest or earlier same-slot operation index."
    )
    offset: base.NonNegativeInt
    expected: base.NonEmptyText
    value: base.BoundedText


class TextRangeReplace(Contract):
    operation: Literal["content.replace_range"]
    across_blocks: bool = False
    nested_blocks: bool = False
    resource: str
    container_path: ElementPath
    expected_sha256: SHA256
    start: TextLocation
    start_offset: base.NonNegativeInt
    end: TextLocation
    end_offset: Annotated[int, Field(ge=1)]
    expected: base.NonEmptyText
    value: base.BoundedText


class SpineReorder(Contract):
    operation: Literal["spine.reorder"]
    expected: NonEmptyOrder
    order: NonEmptyOrder


class NavigationRename(Contract):
    operation: Literal["navigation.rename"]
    section: Literal["toc", "landmarks", "page-list"] = "toc"
    resource: str
    path: ElementPath
    expected_href: str | None
    expected: base.BoundedText
    value: base.NonEmptyText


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
    expected_id: XMLID
    value: XMLID
    expected_references: ReferenceCount


class ImageTransform(Contract):
    model_config = ConfigDict(
        json_schema_extra=base.conditional_integer("width", {"type": "integer"}, "height")
    )
    operation: Literal["image.transform"]
    resource: str
    expected_sha256: SHA256
    destination: str
    id: XMLID
    format: Literal["png", "jpeg", "webp"]
    width: Annotated[int, Field(ge=1, le=10000)] | None = None
    height: Annotated[int, Field(ge=1, le=10000)] | None = None
    quality: Annotated[int, Field(ge=1, le=100)] | None = None
    allow_lossy: bool = False
    allow_metadata_loss: bool = False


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
    id: XMLID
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
    id: XMLID
    title: base.TitleText
    language: base.ShortText
    source: str
    sha256: SHA256
    format: Literal["txt", "html", "xhtml", "json"]
    expected_order: NonEmptyOrder
    position: base.NonNegativeInt
    navigation_sha256: SHA256 | None = None


class ChapterRemove(Contract):
    operation: Literal["chapter.remove"]
    resource: str
    expected_sha256: SHA256
    expected_order: NonEmptyOrder
    expected_label: str
    navigation_sha256: SHA256 | None = None


class ChapterSplit(Contract):
    operation: Literal["chapter.split"]
    resource: str
    expected_sha256: SHA256
    expected_order: NonEmptyOrder
    boundary: Annotated[int, Field(ge=1)]
    migrate_references: bool = False
    destination: str
    id: XMLID
    title: base.TitleText


class ChapterMerge(Contract):
    operation: Literal["chapter.merge"]
    resource: str
    expected_sha256: SHA256
    following: str
    following_sha256: SHA256
    expected_order: Annotated[list[str], Field(min_length=2, max_length=100_000)]
    migrate_references: bool = False


class NodeEdit(base.ConditionalOperation):
    field_error = "INVALID_NODE"
    field_policies = edit_fields("content.node", "markup", ("position",))
    scope: Literal["body", "head"] = "body"
    operation: Literal["content.node_add", "content.node_replace", "content.node_remove"]
    resource: str
    path: ElementPath
    expected_sha256: SHA256
    markup: base.BoundedText | None = None
    position: base.NonNegativeInt | None = None


class NodeTransfer(Contract):
    operation: Literal["content.node_move", "content.node_copy"]
    resource: str
    path: ElementPath
    expected_sha256: SHA256
    parent_path: ElementPath
    parent_sha256: SHA256
    position: base.NonNegativeInt


class NodeMoveBetween(Contract):
    operation: Literal["content.node_move_between", "content.node_copy_between"]
    resource: str
    path: ElementPath
    expected_sha256: SHA256
    destination: str
    parent_path: ElementPath
    parent_sha256: SHA256
    position: base.NonNegativeInt


class AttributeEdit(Contract):
    scope: Literal["body", "head"] = "body"
    operation: Literal["content.attribute"]
    resource: str
    path: ElementPath
    expected_sha256: SHA256
    name: base.ShortText
    expected: str | None
    value: base.BoundedText | None


RulePath = Annotated[list[Annotated[int, Field(ge=0)]], Field(max_length=32)]


class StylesheetEdit(base.ConditionalOperation):
    field_error = "INVALID_CSS"
    parent_path: RulePath = Field(default_factory=list)
    resource: str
    path: ElementPath | None = None
    expected_sha256: SHA256
    index: base.NonNegativeInt
    css: base.NonEmptyText | None = None


class RuleEdit(StylesheetEdit):
    field_policies = edit_fields("style.rule", "css")
    operation: Literal["style.rule_add", "style.rule_replace", "style.rule_remove"]


class DeclarationEdit(StylesheetEdit):
    field_policies = edit_fields("style.declaration", "css")
    operation: Literal[
        "style.declaration_add", "style.declaration_remove", "style.declaration_replace"
    ]
    rule: base.NonNegativeInt


class StyleCopyBetween(Contract):
    operation: Literal["style.copy_between"]
    resource: str
    path: ElementPath
    expected_sha256: SHA256
    destination: str
    head_sha256: SHA256
    position: base.NonNegativeInt


class InlineDeclarationEdit(base.ConditionalOperation):
    field_error = "INVALID_CSS"
    field_policies = edit_fields("style.inline", "css")
    operation: Literal["style.inline_add", "style.inline_replace", "style.inline_remove"]
    resource: str
    path: ElementPath
    expected_sha256: SHA256
    index: base.NonNegativeInt
    css: base.NonEmptyText | None = None


class AssetEdit(base.ConditionalOperation):
    field_policies = frozendict(
        {
            "resource.add": (("id", "media_type", "source", "sha256"), ("expected_sha256",)),
            "resource.replace": (("expected_sha256", "source", "sha256"), ("id", "media_type")),
            "resource.remove": (("expected_sha256",), ("id", "media_type", "source", "sha256")),
        }
    )
    operation: Literal["resource.add", "resource.replace", "resource.remove"]
    resource: str
    expected_sha256: SHA256 | None = None
    id: XMLID | None = None
    media_type: (
        Literal["image/png", "image/jpeg", "image/gif", "image/webp", "image/svg+xml", "text/css"]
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
    value: base.BoundedText | None


class SpineItemEdit(base.ConditionalOperation):
    field_error = "INVALID_SPINE"
    field_policies = frozendict(
        {
            "spine.item_add": (("position",), ()),
            "spine.item_remove": ((), ("position", "linear", "properties")),
        }
    )
    operation: Literal["spine.item_add", "spine.item_remove"]
    expected_sha256: SHA256
    idref: base.ShortText
    position: base.NonNegativeInt | None = None
    linear: Literal["yes", "no"] | None = None
    properties: Annotated[str, Field(max_length=1000)] | None = None


class NavigationTreeEdit(base.ConditionalOperation):
    field_policies = frozendict(
        {
            "navigation.node_add": (("label", "href", "position"), ("path",)),
            "navigation.node_remove": (("path",), ("label", "href", "position", "parent_path")),
            "navigation.node_move": (("path", "position"), ("label", "href")),
            "navigation.target_replace": (("path", "href"), ("label", "position", "parent_path")),
        }
    )
    operation: Literal[
        "navigation.node_add",
        "navigation.node_remove",
        "navigation.node_move",
        "navigation.target_replace",
    ]
    resource: str
    section: Literal["toc", "landmarks", "page-list"] = "toc"
    expected_sha256: SHA256
    path: base.NavigationPath | None = None
    parent_path: base.NavigationPath | None = None
    position: base.NonNegativeInt | None = None
    label: base.TitleText | None = None
    href: Annotated[str, Field(min_length=1, max_length=4096)] | None = None


MetadataEdit = MetadataReplace | MetadataAdd | MetadataRemove | MetadataNodeEdit | IdentifierReplace
CoverEdit = CoverReplace | CoverSet
TextEdit = TextReplace | TextRangeReplace
Rename = ResourceRename | AnchorRename
FontWrite = FontReplace | FontEmbed
ChapterStructure = ChapterSplit | ChapterMerge
ChapterEdit = ChapterAdd | ChapterRemove | ChapterStructure
StyleEdit = RuleEdit | DeclarationEdit | InlineDeclarationEdit
DocumentOperation = TextEdit | NodeEdit | NodeTransfer | AttributeEdit | StyleEdit
StructureEdit = ChapterEdit | AssetEdit | NodeMoveBetween | StyleCopyBetween
StructuralResource = FontDeobfuscate | StructureEdit | Rename | ImageTransform
ResourceOperation = StructuralResource | CoverEdit | FontWrite
BookEdit = MetadataEdit | CoverEdit | TextEdit | SpineReorder | NavigationRename
MediaEdit = Rename | ImageTransform | FontDeobfuscate | FontWrite
NodeOperation = NodeEdit | NodeTransfer | NodeMoveBetween | AttributeEdit
PackageEdit = PackageAttribute | SpineItemEdit | NavigationTreeEdit
Operation = (
    BookEdit
    | MediaEdit
    | ChapterEdit
    | NodeOperation
    | StyleEdit
    | StyleCopyBetween
    | AssetEdit
    | PackageEdit
)


class EditRequestFields(Contract):
    source: str
    output: str
    source_sha256: SHA256 = Field(description="SHA-256 of the entire original EPUB.")
    overwrite_source: bool = Field(
        default=False, description="Requires explicit authorization to replace the source."
    )
    allow_existing_errors: bool = Field(
        default=False,
        description="Requires approval to preserve eligible unchanged baseline errors.",
    )
    repair_mimetype: bool = True


class EditRequest(EditRequestFields):
    operations: Annotated[list[Operation], Field(max_length=1000)]
