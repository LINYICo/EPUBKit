from typing import Annotated, Literal, get_args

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


class EPUBError(Exception):
    def __init__(
        self, code: str, message: str, details: dict[str, object] | None = None
    ):
        super().__init__(message)
        self.code = code
        self.details = details


def operation_tags(model: type[Contract]) -> tuple[str, ...]:
    return get_args(model.model_fields["operation"].annotation)
