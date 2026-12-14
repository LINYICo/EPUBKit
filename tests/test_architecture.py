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
from epubkit.draft import contracts, native, service, snapshot, store
from epubkit.engine import validate_query
from epubkit.models import base, edit, publication, query, results
from epubkit.publication import atomic
from epubkit.tools.content import chapters, document
from epubkit.tools.css import syntax
from epubkit.tools.resources import images, references


def test_contract_exports() -> None:
    assert models.Contract is base.Contract
    assert models.EPUBError is base.EPUBError
    assert models.EditRequest is edit.EditRequest
    assert models.QueryRequest is query.QueryRequest
    assert models.CreateRequest is publication.CreateRequest
    assert models.PreviewPrepare is results.PreviewPrepare
    assert all(issubclass(operation, base.Contract) for operation in get_args(edit.Operation))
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
        (atomic, ("epubkit.book", "epubkit.models", "epubkit.validation")),
    ):
        assert all(
            any(name == prefix or name.startswith(prefix + ".") for prefix in allowed)
            for name in imports_of(module)
        ), module.__name__
    assert "epubkit.publication.build" not in imports_of(chapters)
    assert "epubkit.engine" not in imports_of(native)
    assert validate_query is query.validate_query
    assert not imports_of(base)
    assert "epubkit.tools.resources.assets" not in imports_of(images)
    assert "epubkit.publication.build" not in imports_of(store)
    assert "epubkit.tools.fonts.core" not in imports_of(store)


def persistence_imports(source: str) -> set[str]:
    names = set()
    nodes = list(ast.walk(ast.parse(source)))
    loaders = {"import_module", "__import__"}
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module in {"importlib", "builtins"}:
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
                f"{node.module}.{alias.name}" if node.module else alias.name for alias in node.names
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
                name for name in violations if name.split(".")[0] not in {"epubkit", "draft"}
            }
        assert not violations, (
            f"{relative}: keep SQLite and draft persistence inside epubkit.draft: "
            f"{sorted(violations)}"
        )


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


@pytest.mark.parametrize("folder", ["src", "tests"])
def test_source_has_no_prose_comments(folder: str) -> None:
    root = Path(__file__).resolve().parents[1] / folder
    for path in root.rglob("*.py"):
        assert not (comments := code_comments(path.read_text(encoding="utf-8"))), (
            f"{path.relative_to(root)}: express the rule in code or a test: {comments}"
        )


def test_comment_probe() -> None:
    assert code_comments('value = "# literal"\n# prose\nvalue = 1  # noqa: F841\n') == ["# prose"]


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


def test_local_verification_only() -> None:
    workflows = Path(__file__).resolve().parents[1] / ".github" / "workflows"
    assert not [p for p in workflows.glob("*") if p.suffix.lower() in {".yml", ".yaml"}], (
        "Run verification locally using tests/README.md"
    )
