from typing import get_args

import pytest

from epubkit.draft import contracts
from epubkit.engine import tool_specs, validate_query
from epubkit.models import base, edit, query, results
from epubkit.tools.content import document


def test_operation_discovery_contracts() -> None:
    specs = tool_specs(False)
    assert specs["operations"] == [
        tag for model in get_args(edit.Operation) for tag in base.operation_tags(model)
    ]
    assert specs["publication_operations"] == [
        "publication.create",
        "publication.export",
    ]
    assert specs["transaction_operations"] == [
        "transaction.prepare",
        "transaction.commit",
        "transaction.abort",
        "transaction.prune",
        "transaction.recover",
    ]
    assert specs["draft_operations"] == [
        "draft.create",
        "draft.edit",
        "draft.publish",
        "draft.query",
        "draft.backup",
        "draft.restore",
        "draft.recover",
        "draft.undo",
    ]


def test_scoped_tool_discovery() -> None:
    specs = tool_specs(True, "font")
    operations = specs["operations"]
    assert isinstance(operations, list)
    assert all(tag.startswith("font.") for tag in operations)
    schemas = specs["operation_schemas"]
    assert isinstance(schemas, dict)
    assert "FontEmbed" in schemas
    assert "ChapterSplit" not in schemas
    assert "request_schema" not in specs
    assert "batch_query_schema" in tool_specs(True, "query")


def test_exact_operation_discovery() -> None:
    specs = tool_specs(True, operation="content.replace_text")
    assert specs["operations"] == ["content.replace_text"]
    schemas = specs["operation_schemas"]
    assert isinstance(schemas, dict)
    assert set(schemas) == {"TextReplace"}
    assert "edit_request_fields" in specs
    assert tool_specs(False, operation="draft.edit")["draft_operations"] == [
        "draft.edit"
    ]
    assert tool_specs(False, operation="transaction.abort")["operations"] == [
        "transaction.abort"
    ]


def test_recovery_queries_are_valid_contracts() -> None:
    operation = edit.TextReplace(
        operation="content.replace_text",
        target=edit.TextLocation(resource="chapter.xhtml", path=[2, 1], slot="text"),
        slot_sha256="0" * 64,
        offset=0,
        expected="old",
        value="new",
    )
    error = base.EPUBError("STALE_TARGET", "Changed")
    query.operation_error(error, 2, operation)
    assert error.details is not None
    recovery = error.details["recovery"]
    assert isinstance(recovery, dict)
    assert recovery["prefix_count"] == 2
    for options in recovery["queries"]:
        validate_query(query.QueryRequest(source="book.epub", **options))
    style = edit.DeclarationEdit(
        operation="style.declaration_remove",
        resource="styles/main.css",
        rule=0,
        index=1,
        parent_path=[2],
        expected_sha256="0" * 64,
    )
    assert query.recovery_queries(style) == [
        query.QueryOptions(kind="rules", resource=style.resource, rule_parent=[2])
    ]
    blocked = base.EPUBError("INVALID_BINDING", "Bad binding")
    query.operation_error(blocked, 2, operation)
    assert blocked.details is not None and "recovery" not in blocked.details


def test_resource_rename_recovery_queries() -> None:
    operation = edit.ResourceRename(
        operation="resource.rename",
        resource="images/old.png",
        expected_sha256="0" * 64,
        destination="images/new.png",
        expected_references=1,
    )
    hints = query.recovery_queries(operation)
    assert [hint.kind for hint in hints] == ["resources", "references"]
    assert hints[0].include_digest
    for hint in hints:
        validate_query(query.QueryRequest(source="book.epub", **hint.model_dump()))


def test_node_query_markup_selection() -> None:
    tree = document.parse_document(
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>T</title></head>'
        b"<body><p>Text</p></body></html>"
    )
    request = query.QueryRequest(
        source="book.epub", kind="nodes", resource="chapter.xhtml", xpath="//h:p"
    )
    full = document.query_document_nodes(tree, request)
    compact = document.query_document_nodes(
        tree, request.model_copy(update={"include_markup": False})
    )
    assert len(full.nodes) == len(compact.nodes) == 1
    assert full.nodes[0].markup is not None
    assert compact.nodes[0].markup is None
    assert full.nodes[0].model_dump(exclude={"markup"}) == compact.nodes[0].model_dump(
        exclude={"markup"}
    )
    with pytest.raises(base.EPUBError, match="Markup selection"):
        validate_query(
            query.QueryRequest(source="book.epub", kind="spine", include_markup=False)
        )


@pytest.mark.parametrize(
    ("tag", "model"),
    [
        ("content.node_remove", "NodeEdit"),
        ("style.rule_replace", "RuleEdit"),
        ("transaction.abort", "PreviewAction"),
        ("draft.restore", "DraftBackup"),
        ("draft.chapter_put", "DraftChapterPut"),
    ],
)
def test_exact_schema_exposes_only_requested_tag(tag: str, model: str) -> None:
    specs = tool_specs(True, operation=tag)
    schemas = specs["operation_schemas"]
    assert isinstance(schemas, dict)
    field = schemas[model]["properties"]["operation"]
    assert field["const"] == tag
    assert "enum" not in field
    if tag == "draft.chapter_put":
        assert specs["draft_edit_operations"] == [tag]
        assert "draft_edit_request_fields" in specs


def test_draft_discovery_lists_nested_operations() -> None:
    specs = tool_specs(False)
    assert specs["draft_edit_operations"] == [
        tag
        for model in get_args(get_args(contracts.DraftOperation)[0])
        for tag in base.operation_tags(model)
    ]


@pytest.mark.parametrize(
    "model",
    [
        edit.MetadataNodeEdit,
        edit.NodeEdit,
        edit.RuleEdit,
        edit.DeclarationEdit,
        edit.InlineDeclarationEdit,
        edit.AssetEdit,
        edit.SpineItemEdit,
        edit.NavigationTreeEdit,
    ],
)
def test_conditional_operation_contracts(
    model: type[base.ConditionalOperation],
) -> None:
    assert set(model.field_policies) == set(base.operation_tags(model))
    family = model.model_json_schema()
    assert len(family["allOf"]) == len(model.field_policies)
    assert (
        edit.EditRequest.model_json_schema()["$defs"][model.__name__]["allOf"]
        == family["allOf"]
    )
    samples: dict[str, object] = {
        "resource": "styles/main.css",
        "path": [1],
        "parent_path": [1],
        "expected_sha256": "0" * 64,
        "index": 0,
        "rule": 0,
        "idref": "item",
        "position": 0,
        "markup": "<p>Text</p>",
        "css": "p { color: red; }",
        "id": "asset",
        "source": "input.css",
        "media_type": "text/css",
        "sha256": "1" * 64,
        "linear": "yes",
        "properties": "page-spread-left",
        "label": "Chapter",
        "href": "chapter.xhtml",
    }
    for tag, (required, null_only) in model.field_policies.items():
        schema = base.operation_schema(model, tag)
        assert set(required) <= set(schema["required"])
        properties = schema["properties"]
        request = {
            name: samples[name] for name in schema["required"] if name != "operation"
        }
        request["operation"] = tag
        model.model_validate(request).check_fields()
        model.model_validate({**request, **dict.fromkeys(null_only)}).check_fields()
        for name in required:
            assert "anyOf" not in properties[name]
            assert properties[name].get("type") != "null"
            assert "default" not in properties[name]
            missing = {key: value for key, value in request.items() if key != name}
            for invalid in (missing, {**request, name: None}):
                instance = model.model_validate(invalid)
                with pytest.raises(base.EPUBError) as failure:
                    instance.check_fields()
                assert failure.value.details == {
                    "missing_fields": [name],
                    "forbidden_fields": [],
                }
        for name in null_only:
            assert properties[name]["type"] == "null"
            instance = model.model_validate({**request, name: samples[name]})
            with pytest.raises(base.EPUBError) as failure:
                instance.check_fields()
            assert failure.value.details == {
                "missing_fields": [],
                "forbidden_fields": [name],
            }


@pytest.mark.parametrize("kind", get_args(query.QueryKind))
def test_exact_query_schema(kind: str) -> None:
    specs = tool_specs(True, operation=f"query.{kind}")
    assert specs["query_kinds"] == [kind]
    schema = query.query_schema(kind)
    assert specs["query_schema"] == schema
    assert schema["properties"]["kind"]["const"] == kind
    assert ("kind" in schema["required"]) == (kind != "content")
    for name, kinds, default, _ in query.QUERY_FIELDS:
        if kind not in kinds:
            assert schema["properties"][name]["const"] == default
    assert len(schema["allOf"]) == 3


@pytest.mark.parametrize(
    ("kind", "fields"),
    [
        ("bytes", {"resource"}),
        ("nodes", {"resource"}),
        ("rules", {"resource"}),
        ("selector", {"selector"}),
    ],
)
def test_query_schema_requires_non_null_query_inputs(
    kind: str, fields: set[str]
) -> None:
    exact = query.query_schema(kind)
    assert set(exact["required"]) == {"source", "kind", *fields}
    for field in fields:
        assert "anyOf" not in exact["properties"][field]
        assert "default" not in exact["properties"][field]
    batch_options = query.BatchQuery.model_json_schema()["$defs"]["QueryOptions"]
    condition = next(
        rule["then"]
        for rule in batch_options["allOf"]
        if rule["if"].get("properties") == {"kind": {"const": kind}}
    )
    assert set(condition["required"]) == fields
    assert all(
        constraint.get("not") == {"type": "null"}
        for constraint in condition["properties"].values()
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "nodes", "text": "x"},
        {"kind": "content", "path": [1]},
        {"kind": "references", "count_only": True, "offset": 1},
        {"kind": "nodes", "xpath": "//h:p", "path": [1]},
        {"kind": "spine", "resource": "OPS/chapter.xhtml"},
    ],
)
def test_query_semantic_constraints(payload: dict[str, object]) -> None:
    request = query.QueryRequest.model_validate({"source": "book.epub", **payload})
    with pytest.raises(base.EPUBError, match=".") as failure:
        validate_query(request)
    assert failure.value.code == "INVALID_QUERY"


def test_preview_creation_rejects_staged_queries_in_schema() -> None:
    schema = results.PreviewPrepare.model_json_schema()
    assert schema["if"]["properties"]["plan"]["properties"]["operation"] == {
        "const": "publication.create"
    }
    assert schema["then"]["properties"]["staged_queries"]["maxItems"] == 0


def test_draft_query_schema_describes_required_nested_inputs() -> None:
    schema = contracts.DraftQuery.model_json_schema()
    native, text = schema["allOf"]
    assert native["then"]["required"] == ["native"]
    assert native["else"]["properties"]["native"] == {"type": "null"}
    nested = native["then"]["properties"]["native"]
    assert nested["required"] == ["resource"]
    assert set(nested["properties"]["kind"]["enum"]) == {
        "content",
        "nodes",
        "rules",
        "style_inventory",
    }
    assert nested["properties"]["resource"] == {"type": "string"}
    assert nested["if"] == {"properties": {"kind": {"const": "content"}}}
    assert nested["then"]["required"] == ["text"]
    assert nested["then"]["properties"]["text"] == {"type": "string"}
    assert text["then"]["required"] == ["resource"]


def test_compact_retains_populated_default_list() -> None:
    result = query.QueryResult()
    result.resources.append(
        query.ResourceInfo(id="asset", href="asset.css", media_type="text/css")
    )
    assert result.compact_dump()["resources"] == result.model_dump()["resources"]
    assert result.compact_dump()["next_offset"] is None
