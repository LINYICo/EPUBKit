from typing import Annotated, Literal

from pydantic import Field

from epubkit.models.base import SHA256, Contract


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


class CreateFont(Contract):
    source: str
    sha256: SHA256
    filename: Annotated[
        str,
        Field(
            pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*\.(ttf|otf|woff|woff2)$",
            max_length=128,
        ),
    ]
    license_confirmed: Literal[True]


class CreateMetadata(Contract):
    field: Literal[
        "description",
        "publisher",
        "subject",
        "rights",
        "contributor",
        "date",
        "type",
        "format",
        "source",
        "relation",
        "coverage",
        "schema:accessMode",
        "schema:accessModeSufficient",
        "schema:accessibilityFeature",
        "schema:accessibilityHazard",
        "schema:accessibilitySummary",
        "dcterms:conformsTo",
        "a11y:certifiedBy",
    ]
    value: Annotated[str, Field(min_length=1, max_length=100_000)]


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
    metadata: Annotated[list[CreateMetadata], Field(max_length=1000)] = Field(
        default_factory=list
    )
    fonts: Annotated[list[CreateFont], Field(max_length=1000)] = Field(
        default_factory=list
    )
    stylesheets: Annotated[list[CreateStylesheet], Field(max_length=1000)] = Field(
        default_factory=list
    )


class ExportRequest(Contract):
    operation: Literal["publication.export"]
    source: str
    source_sha256: SHA256
    output: str
    format: Literal["txt", "html", "xhtml", "json", "bundle"]
    resource: str | None = None


class ExportResult(Contract):
    path: str
    format: Literal["txt", "html", "xhtml", "json", "bundle"]
    source_sha256: SHA256
    output_sha256: SHA256
    resources: list[str]
    losses: list[str]
    published: Literal[True] = True
    durability_issue: str | None = None
