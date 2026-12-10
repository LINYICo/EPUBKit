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


def recovery_queries(operation: dict[str, object]) -> list[dict[str, object]]:
    tag = operation.get("operation")
    resource = operation.get("resource")
    path = operation.get("path")
    if tag == "content.replace_text":
        target = operation.get("target")
        if not isinstance(target, dict):
            return []
        queries: list[dict[str, object]] = [
            {"kind": "nodes", "resource": target["resource"], "path": target["path"]}
        ]
        expected = operation.get("expected")
        if isinstance(expected, str) and 0 < len(expected) <= 1000:
            queries.append(
                {"kind": "content", "resource": target["resource"], "text": expected}
            )
        return queries
    if tag == "content.replace_range":
        return [
            {
                "kind": "nodes",
                "resource": resource,
                "path": operation["container_path"],
            }
        ]
    if tag in (
        "content.node_add",
        "content.node_replace",
        "content.node_remove",
        "content.attribute",
        "style.inline_add",
        "style.inline_replace",
        "style.inline_remove",
    ):
        return [
            {
                "kind": "nodes",
                "resource": resource,
                "path": path,
                "node_scope": operation.get("scope", "body"),
            }
        ]
    if tag in (
        "style.rule_add",
        "style.rule_replace",
        "style.rule_remove",
        "style.declaration_add",
        "style.declaration_replace",
        "style.declaration_remove",
    ):
        return [
            {
                "kind": "rules",
                "resource": resource,
                "path": path,
                "rule_parent": operation.get("parent_path", []),
            }
        ]
    if tag == "style.replace":
        return [
            {
                "kind": "styles",
                "resource": resource,
                "selector": operation["selector"],
            }
        ]
    if tag in ("metadata.node_add", "metadata.node_replace", "metadata.node_remove"):
        return [{"kind": "metadata", "path": path}]
    if tag == "package.attribute":
        return [{"kind": "package", "path": path}]
    if tag == "spine.reorder":
        return [{"kind": "spine"}]
    return []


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
    queries = recovery_queries(data) if exc.code == "STALE_TARGET" else []
    recovery: dict[str, object] = {}
    if queries:
        recovery["recovery"] = {
            "action": "review_and_requery",
            "source_kind": "draft" if draft else "epub",
            "prefix_count": index,
            "queries": queries,
        }
    exc.details = {
        "operation_index": index,
        "operation": data.get("operation"),
        "target": target,
        "expected": expected,
        **recovery,
        **(exc.details or {}),
    }
