from typing import Annotated, ClassVar, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema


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


FieldPolicy = tuple[tuple[str, ...], tuple[str, ...]]


def field_constraints(policy: FieldPolicy) -> JsonSchemaValue:
    required, null_only = policy
    return {
        "required": list(required),
        "properties": {
            **{name: {"not": {"type": "null"}} for name in required},
            **{name: {"type": "null"} for name in null_only},
        },
    }


class ConditionalOperation(Contract):
    field_policies: ClassVar[dict[str, FieldPolicy]] = {}
    field_error: ClassVar[str] = "INVALID_TARGET"

    def check_fields(self) -> None:
        required, null_only = self.field_policies[self.__dict__["operation"]]
        missing = [name for name in required if getattr(self, name) is None]
        forbidden = [name for name in null_only if getattr(self, name) is not None]
        if missing or forbidden:
            raise EPUBError(
                self.field_error,
                "Operation fields do not match the selected tag",
                {"missing_fields": missing, "forbidden_fields": forbidden},
            )

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        schema = handler.resolve_ref_schema(handler(core_schema))
        schema["allOf"] = [
            {
                "if": {
                    "properties": {"operation": {"const": tag}},
                    "required": ["operation"],
                },
                "then": field_constraints(policy),
            }
            for tag, policy in cls.field_policies.items()
        ]
        return schema


def operation_tags(model: type[Contract]) -> tuple[str, ...]:
    return get_args(model.model_fields["operation"].annotation)


def require_non_null_property(schema: JsonSchemaValue, name: str) -> None:
    prop = schema["properties"][name]
    variants = prop.pop("anyOf")
    prop.pop("default", None)
    prop.update(next(item for item in variants if item != {"type": "null"}))


def operation_schema(
    model: type[Contract], operation: str | None = None
) -> JsonSchemaValue:
    schema = model.model_json_schema()
    if operation is not None:
        field = schema["properties"]["operation"]
        field.pop("enum", None)
        field["const"] = operation
        if issubclass(model, ConditionalOperation):
            required, null_only = model.field_policies[operation]
            schema.pop("allOf", None)
            schema["required"] = list(
                dict.fromkeys(schema["required"] + list(required))
            )
            for name in required:
                require_non_null_property(schema, name)
            for name in null_only:
                prop = schema["properties"][name]
                schema["properties"][name] = {
                    "title": prop["title"],
                    "type": "null",
                    "default": None,
                }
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
