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


def operation_schema(
    model: type[Contract], operation: str | None = None
) -> dict[str, object]:
    schema = model.model_json_schema()
    if operation is not None:
        field = schema["properties"]["operation"]
        field.pop("enum", None)
        field["const"] = operation
    return schema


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
        from epubkit.models.query import recovery_queries

        queries = recovery_queries(operation)
        if queries:
            recovery["recovery"] = {
                "action": "review_and_requery",
                "source_kind": "draft" if draft else "epub",
                "prefix_count": index,
                "queries": [query.model_dump(exclude_unset=True) for query in queries],
            }
    exc.details = {
        "operation_index": index,
        "operation": data.get("operation"),
        "target": target,
        "expected": expected,
        **recovery,
        **(exc.details or {}),
    }
