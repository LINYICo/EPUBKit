from typing import Annotated, Literal

from pydantic import ConfigDict, Field, field_validator

from epubkit.models import (
    SHA256,
    AttributeEdit,
    ChapterMerge,
    ChapterSplit,
    Contract,
    CreateChapter,
    CreateCover,
    CreateFont,
    CreateImage,
    CreateMetadata,
    CreateStylesheet,
    DeclarationEdit,
    InlineDeclarationEdit,
    NodeEdit,
    NodeMoveBetween,
    NodeTransfer,
    QueryRequest,
    RuleEdit,
    StyleReplace,
    TextRangeReplace,
    TextReplace,
)

Revision = Annotated[int, Field(ge=0)]
ChapterID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]


class DraftMetadata(Contract):
    title: Annotated[str, Field(min_length=1, max_length=1000)]
    language: Annotated[str, Field(min_length=1, max_length=128)]
    extra: Annotated[list[CreateMetadata], Field(max_length=1000)] = Field(
        default_factory=list
    )
    creators: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=1000)]],
        Field(max_length=100),
    ] = Field(default_factory=list)


class DraftCreate(Contract):
    operation: Literal["draft.create"]
    output: str
    metadata: DraftMetadata
    layout: Literal["reflowable", "pre-paginated"] = "reflowable"
    identifier: Annotated[str, Field(min_length=1, max_length=1000)] | None = None


class DraftChapterPut(Contract):
    operation: Literal["draft.chapter_put"]
    id: ChapterID
    chapter: CreateChapter = Field(
        json_schema_extra={
            "required": ["filename"],
            "properties": {"filename": {"type": "string"}},
        }
    )
    expected_sha256: SHA256 | None = None

    @field_validator("chapter")
    @classmethod
    def require_filename(cls, chapter: CreateChapter) -> CreateChapter:
        if chapter.filename is None:
            raise ValueError("Draft chapter requires an explicit filename")
        return chapter


class DraftChapterRemove(Contract):
    operation: Literal["draft.chapter_remove"]
    id: ChapterID
    expected_sha256: SHA256


class DraftReorder(Contract):
    operation: Literal["draft.reorder"]
    order: Annotated[list[ChapterID], Field(max_length=1000)]


class DraftMetadataSet(Contract):
    operation: Literal["draft.metadata_set"]
    metadata: DraftMetadata


class DraftAssetPut(Contract):
    operation: Literal["draft.asset_put"]
    asset: CreateImage | CreateStylesheet | CreateFont
    expected_sha256: SHA256 | None = None


class DraftAssetRemove(Contract):
    operation: Literal["draft.asset_remove"]
    resource: str
    expected_sha256: SHA256


class DraftCoverSet(Contract):
    operation: Literal["draft.cover_set"]
    cover: CreateCover | None


DraftOperation = Annotated[
    DraftChapterPut
    | DraftChapterRemove
    | DraftReorder
    | DraftMetadataSet
    | DraftAssetPut
    | DraftAssetRemove
    | DraftCoverSet
    | TextReplace
    | TextRangeReplace
    | NodeEdit
    | NodeMoveBetween
    | ChapterSplit
    | ChapterMerge
    | NodeTransfer
    | AttributeEdit
    | StyleReplace
    | RuleEdit
    | DeclarationEdit
    | InlineDeclarationEdit,
    Field(discriminator="operation"),
]


class DraftEdit(Contract):
    operation: Literal["draft.edit"]
    source: str
    expected_revision: Revision
    operations: Annotated[list[DraftOperation], Field(min_length=1, max_length=1000)]


DRAFT_NATIVE_QUERY_KINDS = ("content", "nodes", "rules", "styles")


class DraftQuery(Contract):
    model_config = ConfigDict(
        json_schema_extra={
            "allOf": [
                {
                    "if": {
                        "required": ["kind"],
                        "properties": {"kind": {"const": "native"}},
                    },
                    "then": {
                        "required": ["native"],
                        "properties": {
                            "native": {
                                "type": "object",
                                "required": ["resource"],
                                "properties": {
                                    "kind": {"enum": list(DRAFT_NATIVE_QUERY_KINDS)},
                                    "resource": {"type": "string"},
                                },
                                "if": {"properties": {"kind": {"const": "content"}}},
                                "then": {
                                    "required": ["text"],
                                    "properties": {"text": {"type": "string"}},
                                },
                            }
                        },
                    },
                    "else": {"properties": {"native": {"type": "null"}}},
                },
                {
                    "if": {
                        "required": ["kind"],
                        "properties": {"kind": {"const": "text"}},
                    },
                    "then": {
                        "required": ["resource"],
                        "properties": {"resource": {"type": "string"}},
                    },
                },
            ],
        }
    )
    operation: Literal["draft.query"]
    source: str
    kind: Literal[
        "summary",
        "chapters",
        "resources",
        "text",
        "native",
        "references",
        "fonts",
        "integrity",
        "history",
    ] = "summary"
    characters: Annotated[str, Field(max_length=10_000)] | None = None
    native: QueryRequest | None = None
    resource: str | None = None
    offset: Annotated[int, Field(ge=0)] = 0
    limit: Annotated[int, Field(ge=1, le=100)] = 20
    text_offset: Annotated[int, Field(ge=0)] = 0
    text_limit: Annotated[int, Field(ge=1, le=100_000)] = 10_000


class DraftPublish(Contract):
    operation: Literal["draft.publish"]
    source: str
    expected_revision: Revision
    output: str
    prepare: bool = False


class DraftBackup(Contract):
    operation: Literal["draft.backup", "draft.restore"]
    source: str
    expected_revision: Revision
    output: str


class DraftRecover(Contract):
    operation: Literal["draft.recover"]
    source: str
    expected_revision: Revision


class DraftUndo(Contract):
    operation: Literal["draft.undo"]
    source: str
    expected_revision: Revision
    checkpoint: str
    checkpoint_revision: Revision
    checkpoint_sha256: SHA256


DraftRequest = (
    DraftCreate | DraftEdit | DraftPublish | DraftBackup | DraftRecover | DraftUndo
)
