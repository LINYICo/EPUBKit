from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


MetadataField = Literal[
    "title", "creator", "description", "publisher", "subject", "rights",
    "contributor", "date", "language", "type", "format", "source", "relation", "coverage",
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


class CoverReplace(Contract):
    operation: Literal["cover.replace"]
    resource: str
    expected_sha256: SHA256
    image: str
    image_sha256: SHA256


Operation = MetadataReplace | MetadataAdd | MetadataRemove | CoverReplace


class EditRequest(Contract):
    source: str
    output: str
    source_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    operations: Annotated[list[Operation], Field(min_length=1, max_length=1000)]


class Change(Contract):
    field: str
    before: str | None
    after: str | None
    resource: str | None = None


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


class EditResult(Contract):
    path: str
    changed: bool
    version: str
    changes: list[Change]
    validated: bool
    validation: dict[str, object] | None = None


class EPUBError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, object] | None = None):
        super().__init__(message)
        self.code = code
        self.details = details
