import ast
import re
import tokenize
from inspect import getsource
from io import StringIO
from pathlib import Path
from types import ModuleType
from typing import get_args

import pytest

from epubkit import draft, models
from epubkit.book import archive
from epubkit.draft import contracts, native, service, snapshot, store
from epubkit.engine import tool_specs, validate_query
from epubkit.models import base, edit, publication, query, results
from epubkit.publication import atomic
from epubkit.tools.content import document
from epubkit.tools.css import syntax
from epubkit.tools.fonts import migration, ranges, usage
from epubkit.tools.resources import images, references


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
    assert not imports_of(base)
    assert "epubkit.tools.resources.assets" not in imports_of(images)
    assert "epubkit.tools.css.styles" not in imports_of(migration)
    assert "epubkit.tools.css.styles" not in imports_of(usage)
    assert "epubkit.publication.build" not in imports_of(store)
    assert "epubkit.tools.fonts.core" not in imports_of(store)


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


def persistence_imports(source: str) -> set[str]:
    names = set()
    nodes = list(ast.walk(ast.parse(source)))
    loaders = {"import_module", "__import__"}
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module in {
            "importlib",
            "builtins",
        }:
            loaders.update(
                alias.asname or alias.name
                for alias in node.names
                if alias.name in {"import_module", "__import__"}
            )
    for node in nodes:
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                names.add(node.module)
            names.update(
                f"{node.module}.{alias.name}" if node.module else alias.name
                for alias in node.names
            )
        elif isinstance(node, ast.Call):
            function = node.func
            name = (
                function.id
                if isinstance(function, ast.Name)
                else function.attr
                if isinstance(function, ast.Attribute)
                else ""
            )
            argument = (
                node.args[0]
                if node.args
                else next((kw.value for kw in node.keywords if kw.arg == "name"), None)
            )
            if (
                name in loaders
                and isinstance(argument, ast.Constant)
                and isinstance(argument.value, str)
            ):
                names.add(argument.value.lstrip("."))
    return {
        name
        for name in names
        if name.split(".")[0] in {"sqlite3", "_sqlite3", "draft"}
        or name == "epubkit.draft"
        or name.startswith("epubkit.draft.")
    }


@pytest.mark.parametrize(
    "source",
    [
        "import sqlite3",
        "from sqlite3 import connect",
        "from epubkit import draft",
        "from epubkit.draft.store import workspace",
        "from ..draft import store",
        "from . import draft",
        "import_module('epubkit.draft.native')",
        "__import__('sqlite3')",
        "from importlib import import_module as load\nload('epubkit.draft.store')",
        "import_module('.draft.store', 'epubkit')",
        "from builtins import __import__ as load\nload('sqlite3')",
        "from importlib import import_module as load\nload(name='epubkit.draft')",
        "import importlib as loader\nloader.import_module('sqlite3')",
    ],
)
def test_persistence_boundary_detects_violations(source: str) -> None:
    assert persistence_imports(source)


@pytest.mark.parametrize(
    "source",
    [
        "import pathlib",
        "from importlib import import_module as load\nload('epubkit.book.archive')",
        "value = 'sqlite3'",
    ],
)
def test_persistence_boundary_allows_native_imports(source: str) -> None:
    assert not persistence_imports(source)


def test_native_editing_has_no_persistence_dependencies() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "epubkit"
    for path in root.rglob("*.py"):
        relative = path.relative_to(root)
        if relative.parts[0] == "draft":
            continue
        violations = persistence_imports(path.read_text(encoding="utf-8"))
        if relative.name in {"cli.py", "engine.py"} and len(relative.parts) == 1:
            violations = {
                name
                for name in violations
                if name.split(".")[0] not in {"epubkit", "draft"}
            }
        assert not violations, (
            f"{relative}: keep SQLite and draft persistence inside epubkit.draft: "
            f"{sorted(violations)}"
        )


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
    style = edit.StyleReplace(
        operation="style.replace",
        resource="styles/main.css",
        rule=0,
        selector="a" * 1001,
        declaration=0,
        property="color",
        expected="red",
        expected_important=False,
        value="blue",
        important=False,
    )
    options = query.recovery_queries(style)
    assert len(options) == 1 and options[0].selector is None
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


def agent_documents(root: Path) -> tuple[Path, ...]:
    return (
        root / "AGENTS.md",
        root / "SKILL.md",
        root / "README.md",
        *sorted((root / "benchmarks").glob("*.md")),
        *sorted((root / "docs").glob("*.md")),
        *sorted((root / "references").glob("*.md")),
        root / "samples" / "README.md",
        root / "src" / "epubkit" / "samples" / "README.md",
    )


def markdown_links(source: str) -> list[str]:
    return re.findall(r"\]\(([^)]+)\)", source)


def heading_anchors(source: str) -> set[str]:
    anchors: set[str] = set()
    for heading in re.findall(r"^#{1,6} +(.+)$", source, re.MULTILINE):
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        anchor = slug
        index = 1
        while anchor in anchors:
            anchor = f"{slug}-{index}"
            index += 1
        anchors.add(anchor)
    return anchors


def missing_links(path: Path, source: str) -> list[str]:
    missing = []
    for link in markdown_links(source):
        if "://" in link:
            continue
        name, _, anchor = link.partition("#")
        target = path.parent / name if name else path
        if name and not target.exists():
            missing.append(link)
        elif anchor and target.suffix == ".md":
            content = source if target == path else target.read_text(encoding="utf-8")
            if anchor not in heading_anchors(content):
                missing.append(link)
    return missing


def test_agent_reference_links_exist() -> None:
    root = Path(__file__).resolve().parents[1]
    for path in agent_documents(root):
        assert not (missing := missing_links(path, path.read_text(encoding="utf-8"))), (
            f"{path.relative_to(root)}: missing local links {missing}"
        )


def test_missing_link_probe(tmp_path: Path) -> None:
    guide = tmp_path / "guide.md"
    (tmp_path / "valid.md").write_text("# Heading\n", encoding="utf-8")
    assert missing_links(
        guide,
        "# Local\n[valid](valid.md#heading) [local](#local) "
        "[missing](missing.md) [anchor](valid.md#typo) [bad](#typo) "
        "[remote](https://example.org)",
    ) == ["missing.md", "valid.md#typo", "#typo"]


def documented_operations(source: str, categories: set[str]) -> set[str]:
    names = {
        name
        for name in re.findall(r"`([a-z][a-z_]*\.[a-z][a-z_]*)`", source)
        if name.partition(".")[0] in categories
    }
    names.update(
        re.findall(
            r"""--operation(?:\s+|=)["']?([a-zA-Z][\w-]*(?:\.[\w-]+)+)""",
            source,
        )
    )
    return names


def discovery_strings(specs: dict[str, object], key: str) -> set[str]:
    values = specs[key]
    assert isinstance(values, list)
    assert all(isinstance(value, str) for value in values)
    return set(values)


def unknown_documented_operations(source: str, specs: dict[str, object]) -> set[str]:
    categories = discovery_strings(specs, "categories")
    operations = set().union(
        *(
            discovery_strings(specs, name)
            for name in (
                "operations",
                "query_operations",
                "publication_operations",
                "transaction_operations",
                "draft_operations",
                "draft_edit_operations",
            )
        )
    )
    operations.update(
        f"query.{kind}" for kind in discovery_strings(specs, "query_kinds")
    )
    return documented_operations(source, categories) - operations


def test_documented_operations_exist() -> None:
    root = Path(__file__).resolve().parents[1]
    specs = tool_specs(False)
    for path in (
        root / "SKILL.md",
        root / "README.md",
        root / "docs" / "SQLite.md",
        *sorted((root / "references").glob("*.md")),
    ):
        unknown = unknown_documented_operations(path.read_text(encoding="utf-8"), specs)
        assert not unknown, (
            f"{path.name}: discover current operation names: {sorted(unknown)}"
        )


def test_documented_operation_probe() -> None:
    assert unknown_documented_operations(
        "`query.spine` `query.typo` --operation draft.typo "
        "--operation unknown.typo --operation='query.spine.extra' "
        '--operation="query.spine" `error.code` `chapter.filename`',
        tool_specs(False),
    ) == {
        "query.typo",
        "draft.typo",
        "unknown.typo",
        "query.spine.extra",
        "chapter.filename",
    }


def test_all_domain_guides_are_indexed() -> None:
    root = Path(__file__).resolve().parents[1]
    reference = root / "references" / "tools.md"
    source = reference.read_text(encoding="utf-8")
    guide_section = source.partition("## Guides\n")[2].partition("\n## ")[0]
    links = markdown_links(guide_section)
    expected = {path.name for path in reference.parent.glob("*.md")} - {reference.name}
    assert set(links) == expected and len(links) == len(expected), (
        "Index every domain guide exactly once"
    )


def test_documented_resource_limits_match_code() -> None:
    root = Path(__file__).resolve().parents[1]
    source = (root / "references" / "transactions.md").read_text(encoding="utf-8")
    limits = (
        f"Request/XML {archive.MAX_XML_BYTES // 1024**2} MiB; "
        f"archive {archive.MAX_ENTRIES:,} entries and "
        f"{archive.MAX_TOTAL_BYTES // 1024**3} GiB expanded; "
        f"staged {archive.MAX_STAGED_BYTES // 1024**2} MiB; "
        f"reference scan {references.MAX_SCAN_BYTES // 1024**2} MiB and "
        f"{references.MAX_REFERENCES:,} references."
    )
    assert limits in source, "Update operational resource limits from code"


def code_comments(source: str) -> list[str]:
    return [
        token.string
        for token in tokenize.generate_tokens(StringIO(source).readline)
        if token.type == tokenize.COMMENT
        and not re.fullmatch(
            r"# (?:noqa: [A-Z]+\d+(?:, [A-Z]+\d+)*|type: ignore\[[a-z-]+(?:, [a-z-]+)*\])",
            token.string,
        )
    ]


def test_production_source_has_no_prose_comments() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "epubkit"
    for path in root.rglob("*.py"):
        assert not (comments := code_comments(path.read_text(encoding="utf-8"))), (
            f"{path.relative_to(root)}: express the rule in code or a test: {comments}"
        )


def test_comment_probe() -> None:
    assert code_comments('value = "# literal"\n# prose\nvalue = 1  # noqa: F841\n') == [
        "# prose"
    ]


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


def test_draft_chapter_filename_schema() -> None:
    specs = tool_specs(True, operation="draft.chapter_put")
    schemas = specs["operation_schemas"]
    assert isinstance(schemas, dict)
    exact = schemas["DraftChapterPut"]
    nested = contracts.DraftEdit.model_json_schema()["$defs"]["DraftChapterPut"]
    for schema in (exact, nested):
        chapter = schema["properties"]["chapter"]
        assert chapter["required"] == ["filename"]
        assert chapter["properties"]["filename"] == {"type": "string"}
    shared = publication.CreateChapter.model_json_schema()
    assert "filename" not in shared["required"]
    assert {"type": "null"} in shared["properties"]["filename"]["anyOf"]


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
        ("style_cascade", {"resource", "path", "style_property"}),
        ("style_dependencies", {"resource"}),
        ("font_usage", {"resource", "path"}),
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


def test_cascade_schema_preserves_supported_property_spellings() -> None:
    prop = query.query_schema("style_cascade")["properties"]["style_property"]
    assert re.fullmatch(prop["pattern"], "FONT-STRETCH")
    assert re.fullmatch(prop["pattern"], "background-color")
    assert not re.fullmatch(prop["pattern"], "background-image")


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "nodes", "text": "x"},
        {"kind": "content", "path": [1]},
        {"kind": "references", "count_only": True, "offset": 1},
        {"kind": "nodes", "xpath": "//h:p", "path": [1]},
        {"kind": "spine", "resource": "OPS/chapter.xhtml"},
        {"kind": "style_cascade", "resource": "chapter.xhtml", "path": [1]},
        {"kind": "font_usage", "resource": "chapter.xhtml"},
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
        "styles",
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


def test_transaction_flush_releases_parsed_documents() -> None:
    data = (
        b'<html xmlns="http://www.w3.org/1999/xhtml">'
        b"<head><title>Test</title></head><body><p>Text</p></body></html>"
    )
    resource, unchanged = "chapter.xhtml", "unchanged.xhtml"
    edits = document.DocumentEdits({resource, unchanged}, lambda _: data)
    tree = edits.document(resource)
    edits.document(unchanged)
    tree.getroot().find(".//{http://www.w3.org/1999/xhtml}p").text = "Changed"
    edits.dirty.add(resource)
    overlay: dict[str, bytes] = {}
    edits.flush(overlay, release=True)
    assert set(overlay) == {resource}
    assert b"Changed" in overlay[resource]
    assert not edits.trees and not edits.dirty
