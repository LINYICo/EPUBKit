from typing import Annotated, ClassVar, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, GetJsonSchemaHandler
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import CoreSchema


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


DescriptiveField = Literal["description", "publisher", "subject", "rights", "contributor", "date"]
ResourceField = Literal["type", "format", "source", "relation", "coverage"]
MetadataField = Literal["title", "creator", DescriptiveField, "language", ResourceField]
SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
NonNegativeInt = Annotated[int, Field(ge=0)]
NonEmptyText = Annotated[str, Field(min_length=1, max_length=100_000)]
BoundedText = Annotated[str, Field(max_length=100_000)]
ShortText = Annotated[str, Field(min_length=1, max_length=128)]
TitleText = Annotated[str, Field(min_length=1, max_length=1000)]
NavigationPath = Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=128)]


class EPUBError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, object] | None = None):
        super().__init__(message)
        self.code = code
        self.details = details


def reject_if(condition: object, code: str, message: str) -> None:
    if condition:
        raise EPUBError(code, message)


def require_target_digest(
    actual: str, expected: str, message: str, *, field: str = "expected_sha256"
) -> str:
    if actual != expected:
        raise EPUBError("STALE_TARGET", message, {"actual": {field: actual}})
    return actual


FieldPolicy = tuple[tuple[str, ...], tuple[str, ...]]


def condition(field: str, constraint: JsonSchemaValue) -> JsonSchemaValue:
    return {"properties": {field: constraint}, "required": [field]}


def conditional_integer(flag: str, constraint: JsonSchemaValue, field: str) -> JsonSchemaValue:
    return {
        "if": condition(flag, constraint),
        "then": condition(field, {"type": "integer"}),
        "else": {"properties": {field: {"type": "null"}}},
    }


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
    field_policies: ClassVar[frozendict[str, FieldPolicy]] = frozendict()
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
            {"if": condition("operation", {"const": tag}), "then": field_constraints(policy)}
            for tag, policy in cls.field_policies.items()
        ]
        return schema


def operation_tags(model: type[Contract]) -> tuple[str, ...]:
    return get_args(model.model_fields["operation"].annotation)


def require_schema_fields(schema: JsonSchemaValue, required: tuple[str, ...]) -> None:
    schema["required"] = list(dict.fromkeys(schema["required"] + list(required)))
    for name in required:
        prop = schema["properties"][name]
        variants = prop.pop("anyOf")
        prop.pop("default", None)
        prop.update(next(item for item in variants if item != {"type": "null"}))


def operation_schema(model: type[Contract], operation: str | None = None) -> JsonSchemaValue:
    schema = model.model_json_schema()
    if operation is not None:
        field = schema["properties"]["operation"]
        field.pop("enum", None)
        field["const"] = operation
        if issubclass(model, ConditionalOperation):
            required, null_only = model.field_policies[operation]
            schema.pop("allOf", None)
            require_schema_fields(schema, required)
            for name in null_only:
                prop = schema["properties"][name]
                schema["properties"][name] = {
                    "title": prop["title"],
                    "type": "null",
                    "default": None,
                }
    return schema


def name_set(names: str) -> frozenset[str]:
    return frozenset(names.split())
