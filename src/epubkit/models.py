from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class MetadataReplace(Contract):
    field: Literal["title", "creator", "description", "publisher", "subject", "rights"]
    expected: str
    value: Annotated[str, Field(min_length=1, max_length=100_000)]


class EditRequest(Contract):
    source: str
    output: str
    source_sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    operations: Annotated[list[MetadataReplace], Field(min_length=1, max_length=1000)]


class Change(Contract):
    field: str
    before: str
    after: str


class Inspection(Contract):
    version: str
    package: str
    metadata: dict[str, list[str]]
    sha256: str | None = None
    protected: bool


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
