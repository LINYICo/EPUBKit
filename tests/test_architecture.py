import ast
from inspect import getsource
from types import ModuleType
from typing import get_args

from epubkit import draft, models
from epubkit.draft import contracts, native, service, snapshot, store
from epubkit.engine import tool_specs, validate_query
from epubkit.models import base, edit, publication, query, results
from epubkit.publication import atomic
from epubkit.tools.content import document
from epubkit.tools.css import syntax
from epubkit.tools.fonts import ranges
from epubkit.tools.resources import references


def test_contract_exports() -> None:
    assert models.Contract is base.Contract
    assert models.EPUBError is base.EPUBError
    assert models.EditRequest is edit.EditRequest
    assert models.QueryRequest is query.QueryRequest
    assert models.CreateRequest is publication.CreateRequest
    assert models.PreviewPrepare is results.PreviewPrepare
    assert all(
        issubclass(operation, base.Contract) for operation in get_args(edit.Operation)
    )
    assert draft.DraftEdit is contracts.DraftEdit
    assert draft.DraftQuery is contracts.DraftQuery


def test_draft_exports() -> None:
    assert draft.create_draft is store.create_draft
    assert draft.edit_draft is service.edit_draft
    assert draft.query_native is native.query_native
    assert draft.publish_draft is snapshot.publish_draft
    assert draft.query_draft is service.query_draft
    assert draft.recover_draft is store.recover_draft
    assert draft.SCHEMA_VERSION == 1


def imports_of(module: ModuleType) -> set[str]:
    imports: set[str] = set()
    for node in ast.walk(ast.parse(getsource(module))):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            imports.add(node.module)
        elif isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
    return {name for name in imports if name.startswith("epubkit.")}


def test_native_dependency_boundaries() -> None:
    for module, allowed in (
        (syntax, ("epubkit.book", "epubkit.models")),
        (document, ("epubkit.book", "epubkit.models", "epubkit.tools.css.syntax")),
        (references, ("epubkit.book", "epubkit.models", "epubkit.tools.css.syntax")),
        (
            ranges,
            (
                "epubkit.models",
                "epubkit.tools.css.selectors",
                "epubkit.tools.css.syntax",
            ),
        ),
        (atomic, ("epubkit.book", "epubkit.models", "epubkit.validation")),
    ):
        assert all(
            any(name == prefix or name.startswith(prefix + ".") for prefix in allowed)
            for name in imports_of(module)
        ), module.__name__
    assert "epubkit.engine" not in imports_of(native)
    assert validate_query is query.validate_query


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
    assert "FontSubset" in schemas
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
