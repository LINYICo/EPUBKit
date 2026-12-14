from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import pytest

from epubkit.book.archive import path_digest, write_candidate
from epubkit.book.package import Package
from epubkit.engine import query_book, query_many
from epubkit.models import (
    DeclarationEdit,
    EditRequest,
    EPUBError,
    InlineDeclarationEdit,
    QueryRequest,
    RuleEdit,
    StyleCopyBetween,
    StyleInventoryEntry,
)
from epubkit.models.query import QueryOptions
from epubkit.tools import navigation
from epubkit.tools.content import document
from epubkit.tools.css.styles import Stylesheet, StylesheetData
from epubkit.tools.css.syntax import (
    GROUP_RULES,
    REFERENCE_GROUPS,
    css,
    parse_declarations,
    parse_rules,
    walk_rules,
)
from epubkit.transaction import execute
from epubkit.validation import validate
from tests.books import single_chapter
from tests.plans import book_query, epub_plan, run_edits

RESOURCE = "OPS/styles.css"
CHAPTER = "OPS/chapter.xhtml"
XHTML = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">'
    '<head><title>Chapter</title><link rel="stylesheet" href="styles.css" type="text/css"/></head>'
    '<body><h1>Chapter</h1><p id="a" class="lead">One</p><p class="lead">Two</p>'
    "<p>Three</p></body></html>"
)
CSS = (
    "/*keep*/\np.lead { font-size: 1em; color: black; font-size: 1.2em !important; }\n"
    "@media print { p { color: red; } }\n"
    "h1 { margin: 0; }\n"
)


@pytest.fixture
def book(tmp_path: Path) -> Path:
    source = tmp_path / "source.epub"
    return single_chapter(
        source,
        "chapter.xhtml",
        XHTML,
        '<item id="css" href="styles.css" media-type="text/css"/>',
        {RESOURCE: CSS},
    )


def rows(book: Path) -> list[StyleInventoryEntry]:
    return book_query(book, "style_inventory", resource=RESOURCE).style_inventory


def edit(row: StyleInventoryEntry, value: str, important: bool = False) -> DeclarationEdit:
    return DeclarationEdit(
        operation="style.declaration_replace",
        resource=row.resource,
        expected_sha256=row.expected_sha256,
        parent_path=row.rule_path[:-1],
        rule=row.rule_path[-1],
        index=row.index,
        css=f"{row.property}: {value}" + (" !important" if important else ""),
    )


def plan(book: Path, output: Path, *operations: DeclarationEdit) -> EditRequest:
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=list(operations),
    )


def test_style_query(book: Path) -> None:
    result = book_query(book, "style_inventory", selector="p.lead", limit=2, include_digest=True)
    assert result.source_sha256 == path_digest(book)
    assert [(row.property, row.value) for row in result.style_inventory] == [
        ("font-size", "1em"),
        ("color", "black"),
    ]
    assert result.next_offset == 2
    remaining = book_query(book, "style_inventory", selector="p.lead", offset=2)
    assert len(remaining.style_inventory) == 1
    assert remaining.style_inventory[0].important
    assert remaining.next_offset is None


@pytest.mark.parametrize(
    ("groups", "nested"),
    [
        (GROUP_RULES, {"media", "keyframes", "-webkit-keyframes"}),
        (REFERENCE_GROUPS, {"media", "starting-style"}),
    ],
)
def test_css_group_traversal_policy(groups: set[str], nested: set[str]) -> None:
    names = ("media", "keyframes", "-webkit-keyframes", "scope", "starting-style")
    rules = css.parse_stylesheet("".join(f"@{name} {{p {{color:red}}}}" for name in names))
    rows = list(walk_rules(rules, groups))
    assert [address for _, address, _ in rows] == [
        (index, 0) if name in nested else (index,) for index, name in enumerate(names)
    ]


def test_static_selector(book: Path) -> None:
    result = book_query(book, "selector", resource=CHAPTER, selector="body > p.lead", limit=1)
    assert result.selector_matches[0].id == "a"
    assert result.next_offset == 1
    remaining = book_query(book, "selector", resource=CHAPTER, selector="body > p.lead", offset=1)
    assert len(remaining.selector_matches) == 1
    assert remaining.selector_matches[0].classes == ["lead"]
    assert remaining.next_offset is None


@pytest.mark.epubcheck
def test_styles_with_epubcheck(book: Path, tmp_path: Path) -> None:
    accepted, report = validate(book)
    assert accepted, report
    output = tmp_path / "output.epub"
    declarations = rows(book)
    original = path_digest(book)
    first = edit(declarations[0], "1.1em")
    with ZipFile(book) as archive:
        sheet = Stylesheet(Package(archive), RESOURCE)
        sheet.edit(first)
        second = edit(list(sheet.inventory([]))[2], "1.4em", True)
    result = execute(plan(book, output, first, second))
    assert result.validated
    assert path_digest(book) == original
    changed = rows(output)
    assert [row.value for row in changed] == ["1.1em", "black", "1.4em", "red", "0"]
    assert changed[2].important
    with ZipFile(output) as archive:
        data = archive.read(RESOURCE)
        assert b"/*keep*/" in data
        assert b"@media print { p { color: red; } }" in data
        assert archive.read(CHAPTER) == XHTML.encode()


@pytest.mark.parametrize(
    "value", ["red; color: blue", "red; @import url(bad);", " ", "red } p { color: blue"]
)
def test_invalid_value(book: Path, tmp_path: Path, value: str) -> None:
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="Expected one declaration"):
        execute(plan(book, output, edit(rows(book)[1], value)))
    assert not output.exists()


@pytest.mark.parametrize("prefix", [b"", b"\xef\xbb\xbf"])
def test_sheet_digest_once_per_revision(prefix: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    sheet = StylesheetData(RESOURCE, prefix + CSS.encode())
    serialize = css.serialize
    calls = 0

    def counted(tokens):
        nonlocal calls
        if tokens is sheet.rules:
            calls += 1
        return serialize(tokens)

    monkeypatch.setattr(css, "serialize", counted)
    for value in ("2em", "3em"):
        row = next(sheet.inventory([]))
        change = sheet.edit(edit(row, value))
        assert change and change.after == sheet.snapshot()
    data = sheet.serialize()
    assert data == prefix + CSS.replace("1em;", "3em;").encode()
    assert calls == 3
    assert StylesheetData(RESOURCE, data).snapshot() == sheet.snapshot()
    assert sheet.edit(edit(next(sheet.inventory([])), "3em")) is None
    assert sheet.output == data


def test_stale_style_rolls_back(book: Path, tmp_path: Path) -> None:
    row = rows(book)[0]
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="snapshot differs"):
        execute(plan(book, output, edit(row, "2em"), edit(row, "3em")))
    assert not output.exists()


def test_noop_style(book: Path, tmp_path: Path) -> None:
    row = rows(book)[0]
    output = tmp_path / "output.epub"
    result = execute(plan(book, output, edit(row, row.value, row.important)))
    assert not result.changed and not output.exists()


def test_reject_pseudo_element(book: Path) -> None:
    with pytest.raises(EPUBError, match="Pseudo-elements"):
        book_query(book, "selector", selector="p::before")


def test_mixed_css_batch(book: Path, tmp_path: Path, accept_candidate: None) -> None:
    with ZipFile(book) as archive:
        sheet = Stylesheet(Package(archive), RESOURCE)
        first = next(sheet.inventory([]))
        replace = edit(first, "2em")
        sheet.edit(replace)
        add = DeclarationEdit(
            operation="style.declaration_add",
            resource=RESOURCE,
            expected_sha256=sheet.snapshot(),
            rule=first.rule_path[-1],
            index=0,
            css="line-height: 1.5",
        )
        sheet.edit(add)
        rule = RuleEdit(
            operation="style.rule_add",
            resource=RESOURCE,
            expected_sha256=sheet.snapshot(),
            index=len(sheet.rules),
            css="h2 { color: red; }",
        )
        sheet.edit(rule)
        expected = sheet.serialize()
    output = tmp_path / "batch.epub"
    result = run_edits(book, output, replace, add, rule)
    assert result.validated
    with ZipFile(output) as archive:
        assert archive.read(RESOURCE) == expected
        assert archive.read(CHAPTER) == XHTML.encode()


def inventory_book(book: Path, tmp_path: Path) -> Path:
    source = tmp_path / "inventory.epub"
    with ZipFile(book) as archive:
        chapter = (
            archive.read(CHAPTER)
            .replace(b"</head>", b"<style>p { color: blue; }</style></head>")
            .replace(
                b'id="a" class="lead"',
                b'id="a" class="lead" style="color: green; /*keep*/ font-size: 2em;"',
            )
        )
        write_candidate(archive, source, {CHAPTER: chapter})
    return source


def test_style_inventory(book: Path, tmp_path: Path) -> None:
    source = inventory_book(book, tmp_path)
    result = book_query(source, "style_inventory", limit=100)
    assert {row.origin for row in result.style_inventory} == {"external", "embedded", "inline"}
    inline = [row for row in result.style_inventory if row.origin == "inline"]
    assert [row.property for row in inline] == ["color", "font-size"]
    assert all(row.path == [2, 2] for row in inline)
    assert any(row.conditions == ["@media print"] for row in result.style_inventory)
    first = book_query(source, "style_inventory", limit=1)
    assert first.next_offset == 1
    second = book_query(source, "style_inventory", offset=1, limit=1)
    assert second.style_inventory[0] == result.style_inventory[1]


@pytest.mark.epubcheck
def test_inline_crud(book: Path, tmp_path: Path) -> None:
    source = inventory_book(book, tmp_path)
    original = path_digest(source)
    for action, name, value in [
        ("replace", "color", "color: purple !important"),
        ("add", "font-size", "line-height: 1.5"),
        ("remove", "font-size", None),
    ]:
        result = book_query(source, "style_inventory", resource=CHAPTER)
        row = next(
            row for row in result.style_inventory if row.origin == "inline" and row.property == name
        )
        assert row.path is not None
        output = tmp_path / f"{action}.epub"
        operation = InlineDeclarationEdit.model_validate(
            {
                "operation": "style.inline_" + action,
                "resource": CHAPTER,
                "path": row.path,
                "expected_sha256": row.expected_sha256,
                "index": row.index,
                "css": value,
            }
        )
        assert run_edits(source, output, operation).validated
        source = output
    result = book_query(source, "style_inventory", resource=CHAPTER)
    inline = [row for row in result.style_inventory if row.origin == "inline"]
    assert [(row.property, row.value, row.important) for row in inline] == [
        ("color", "purple", True),
        ("line-height", "1.5", False),
    ]
    assert path_digest(tmp_path / "inventory.epub") == original
    with ZipFile(source) as archive:
        assert b"/*keep*/" in archive.read(CHAPTER)
        assert archive.read(RESOURCE) == CSS.encode()


@pytest.mark.parametrize("stale", [False, True])
def test_inline_edit_rejects_invalid(book: Path, tmp_path: Path, stale: bool) -> None:
    source = inventory_book(book, tmp_path)
    original = path_digest(source)
    row = next(
        row
        for row in book_query(source, "style_inventory", resource=CHAPTER).style_inventory
        if row.origin == "inline"
    )
    assert row.path is not None
    output = tmp_path / "rejected.epub"
    with pytest.raises(EPUBError, match="digest" if stale else "one inline"):
        run_edits(
            source,
            output,
            InlineDeclarationEdit(
                operation="style.inline_replace",
                resource=CHAPTER,
                path=row.path,
                expected_sha256="0" * 64 if stale else row.expected_sha256,
                index=row.index,
                css="color: red; color: blue",
            ),
            digest=original,
        )
    assert not output.exists() and path_digest(source) == original


@pytest.mark.epubcheck
def test_embedded_rule_crud(book: Path, tmp_path: Path) -> None:
    source = inventory_book(book, tmp_path)
    original = path_digest(source)
    result = book_query(source, "style_inventory", resource=CHAPTER)
    row = next(row for row in result.style_inventory if row.origin == "embedded")
    assert row.path is not None
    path = row.path
    for action, operation in [
        ("replace", "style.declaration_replace"),
        ("add", "style.rule_add"),
        ("remove", "style.rule_remove"),
    ]:
        rules = book_query(source, "rules", resource=CHAPTER, path=path)
        assert rules.stylesheet_sha256 is not None
        edit: DeclarationEdit | RuleEdit
        if action == "replace":
            edit = DeclarationEdit(
                operation="style.declaration_replace",
                resource=CHAPTER,
                path=path,
                expected_sha256=rules.stylesheet_sha256,
                rule=row.rule_path[-1],
                index=row.index,
                css="color: purple",
            )
        else:
            edit = RuleEdit.model_validate(
                {
                    "operation": operation,
                    "resource": CHAPTER,
                    "path": path,
                    "expected_sha256": rules.stylesheet_sha256,
                    "index": 0,
                    "css": "h1 { color: red; }" if action == "add" else None,
                }
            )
        output = tmp_path / f"embedded-{action}.epub"
        assert run_edits(source, output, edit).validated
        source = output
    with ZipFile(source) as archive:
        assert b"color: purple" in archive.read(CHAPTER)
        assert b"h1 { color: red;" not in archive.read(CHAPTER)
        assert archive.read(RESOURCE) == CSS.encode()
    assert path_digest(tmp_path / "inventory.epub") == original


def test_inventory_rule_conditions(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "dependencies.epub"
    sheet = (
        b"p.lead { color: red; } .absent { color: blue; } "
        b"p:hover { color: green; } p::before { content: 'x'; } "
        b"@media print { #a { color: black; } }"
    )
    with ZipFile(book) as archive:
        write_candidate(archive, source, {RESOURCE: sheet})
    inventory = book_query(source, "style_inventory", resource=RESOURCE)
    assert [(row.rule_path, row.conditions) for row in inventory.style_inventory] == [
        ([0], []),
        ([2], []),
        ([4], []),
        ([6], []),
        ([8, 1], ["@media print"]),
    ]


def test_embedded_rule_stale_digest(book: Path, tmp_path: Path) -> None:
    source = inventory_book(book, tmp_path)
    original = path_digest(source)
    result = book_query(source, "style_inventory", resource=CHAPTER)
    row = next(row for row in result.style_inventory if row.origin == "embedded")
    output = tmp_path / "rejected-embedded.epub"
    with pytest.raises(EPUBError, match="node digest"):
        run_edits(
            source,
            output,
            RuleEdit(
                operation="style.rule_remove",
                resource=CHAPTER,
                path=row.path,
                expected_sha256="0" * 64,
                index=row.rule_path[-1],
            ),
            digest=original,
        )
    assert not output.exists() and path_digest(source) == original


def style_copy_fixture(book: Path, tmp_path: Path, fragment: bool = False) -> Path:
    source = tmp_path / "copy-style.epub"
    destination = "OPS/parts/second.xhtml"
    with ZipFile(book) as archive:
        opf = archive.read("OPS/book.opf").replace(
            b"</manifest>",
            b'<item id="second" href="parts/second.xhtml" media-type="application/xhtml+xml"/>'
            b"</manifest>",
        )
        opf = opf.replace(b"</spine>", b'<itemref idref="second"/></spine>')
        nav = archive.read("OPS/nav.xhtml").replace(
            b"</ol>", b'<li><a href="parts/second.xhtml">Second</a></li></ol>'
        )
        sheet = (
            b"<style>p { background: url(#a); }</style>"
            if fragment
            else b'<style>@import "styles.css"; p { color: blue; }</style>'
        )
        first = archive.read(CHAPTER).replace(b"</head>", sheet + b"</head>")
        second = archive.read(CHAPTER).replace(
            b'<link rel="stylesheet" href="styles.css" type="text/css"/>', b""
        )
        write_candidate(
            archive,
            source,
            {"OPS/book.opf": opf, CHAPTER: first, "OPS/nav.xhtml": nav},
            additions={destination: second},
        )
    return source


def style_copy_plan(
    source: Path, output: Path, path: list[int], stale: bool = False
) -> EditRequest:
    destination = "OPS/parts/second.xhtml"

    def digest(resource: str, path: list[int]) -> str:
        request = QueryRequest(
            source=str(source), kind="nodes", resource=resource, path=path, node_scope="head"
        )
        return query_book(request).nodes[0].sha256

    return epub_plan(
        source,
        output,
        StyleCopyBetween(
            operation="style.copy_between",
            resource=CHAPTER,
            path=path,
            expected_sha256=digest(CHAPTER, path),
            destination=destination,
            head_sha256="0" * 64 if stale else digest(destination, [1]),
            position=1,
        ),
    )


@pytest.mark.parametrize("embedded", [False, True])
@pytest.mark.epubcheck
def test_copy_style_between(book: Path, tmp_path: Path, embedded: bool) -> None:
    source = style_copy_fixture(book, tmp_path)
    original = path_digest(source)
    output = tmp_path / "copied.epub"
    path = [1, 3] if embedded else [1, 2]
    assert execute(style_copy_plan(source, output, path)).validated
    with ZipFile(output) as archive, ZipFile(source) as initial:
        assert archive.read(CHAPTER) == initial.read(CHAPTER)
        assert archive.read(RESOURCE) == initial.read(RESOURCE)
        data = archive.read("OPS/parts/second.xhtml")
        assert b"../styles.css" in data
        assert (b"@import" in data) == embedded
    assert path_digest(source) == original


@pytest.mark.parametrize("stale", [False, True])
def test_copy_style_rejects_unsafe(book: Path, tmp_path: Path, stale: bool) -> None:
    source = style_copy_fixture(book, tmp_path, fragment=True)
    original = path_digest(source)
    output = tmp_path / "rejected-style.epub"
    with pytest.raises(EPUBError, match="digest" if stale else "fragment dependency"):
        execute(style_copy_plan(source, output, [1, 3], stale=stale))
    assert not output.exists() and path_digest(source) == original


@pytest.mark.parametrize("unsafe", [False, True])
def test_nested_scalar_edit_with_unrelated_external_link(
    book: Path, tmp_path: Path, accept_candidate: None, unsafe: bool
) -> None:
    source = tmp_path / "linked.epub"
    chapter = XHTML.replace("</body>", '<p><a href="https://example.org/">Link</a></p></body>')
    with ZipFile(book) as archive:
        write_candidate(archive, source, {CHAPTER: chapter.encode()})
    with ZipFile(source) as archive:
        sheet = Stylesheet(Package(archive), RESOURCE)
        parent = next(index for index, rule in enumerate(sheet.rules) if rule.type == "at-rule")
        operation = DeclarationEdit(
            operation="style.declaration_replace",
            resource=RESOURCE,
            expected_sha256=sheet.snapshot(),
            parent_path=[parent],
            rule=1,
            index=1,
            css="background-image: url(missing.png)" if unsafe else "color: blue",
        )
    output = tmp_path / "edited.epub"
    request = epub_plan(source, output, operation)
    if unsafe:
        with pytest.raises(EPUBError, match="reference coverage"):
            execute(request)
        assert not output.exists()
    else:
        assert execute(request).validated
        with ZipFile(output) as archive:
            assert archive.read(CHAPTER) == chapter.encode()
            assert b"color: blue" in archive.read(RESOURCE)
    assert path_digest(source) == request.source_sha256


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (
            "/*keep*/ color:red; margin:0;",
            ["comment", "whitespace", "declaration", "whitespace", "declaration"],
        ),
        ("p { color:red; }", ["error"]),
        ("@media print {}", ["at-rule"]),
    ],
)
def test_declaration_block_parser(source: str, expected: list[str]) -> None:
    assert [item.type for item in parse_declarations(source)] == expected


def test_rule_block_parser_preserves_positions_and_rejects_declarations() -> None:
    rules = parse_rules("/*keep*/ p:hover {color:red} @media print {p {margin:0}}")
    assert [item.type for item in rules] == [
        "comment",
        "whitespace",
        "qualified-rule",
        "whitespace",
        "at-rule",
    ]
    assert css.serialize(rules[2].prelude).strip() == "p:hover"
    assert [item.type for item in parse_rules("color:red;")] == ["error"]


@pytest.mark.parametrize("operation", ["style.rule_add", "style.rule_replace"])
def test_rule_write_requires_css(book: Path, tmp_path: Path, operation: str) -> None:
    source_sha256 = path_digest(book)
    snapshot = book_query(book, "rules", resource=RESOURCE).stylesheet_sha256
    output = tmp_path / "rejected.epub"
    request = EditRequest.model_validate(
        {
            "source": str(book),
            "output": str(output),
            "source_sha256": source_sha256,
            "operations": [
                {
                    "operation": operation,
                    "resource": RESOURCE,
                    "expected_sha256": snapshot,
                    "index": 0,
                }
            ],
        }
    )
    with pytest.raises(EPUBError) as failure:
        execute(request)
    assert failure.value.code == "INVALID_CSS"
    assert failure.value.details is not None
    assert failure.value.details["operation_index"] == 0
    assert failure.value.details["missing_fields"] == ["css"]
    assert not output.exists() and path_digest(book) == source_sha256


@pytest.mark.parametrize(
    ("property_name", "value", "unsafe"),
    [
        ("color", "red", False),
        ("background-image", "url(missing.png)", True),
        ("color", "var(--ink, url(missing.png))", True),
    ],
)
def test_value_edit_reference_guard(
    book: Path, tmp_path: Path, accept_candidate: None, property_name: str, value: str, unsafe: bool
) -> None:
    source = tmp_path / "value.epub"
    with ZipFile(book) as archive:
        write_candidate(archive, source, {RESOURCE: b"p { background-image: none; color: black; }"})
    output = tmp_path / "edited.epub"
    row = next(row for row in rows(source) if row.property == property_name)
    request = plan(source, output, edit(row, value))
    if unsafe:
        with pytest.raises(EPUBError, match="reference coverage") as failure:
            execute(request)
        assert failure.value.code == "INCOMPLETE_REFERENCES"
        assert not output.exists()
    else:
        assert execute(request).published
        assert next(row.value for row in rows(output) if row.property == property_name) == value
    assert path_digest(source) == request.source_sha256


@pytest.mark.parametrize("value", ["rgb(20, 30, 40)", "var(--ink, hsl(0, 0%, 20%))"])
def test_functional_color_edit_preserves_unscanned_member(
    book: Path, tmp_path: Path, accept_candidate: None, value: str
) -> None:
    source = tmp_path / "with-extra.epub"
    extra = "OPS/vendor.dat"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {RESOURCE: b"p { color: rgba(1, 2, 3, 0.5); }"},
            additions={extra: b"unrelated"},
        )
    row = rows(source)[0]
    operation = edit(row, value)
    output = tmp_path / "edited.epub"
    before = path_digest(source)
    result = run_edits(source, output, operation, digest=before)
    assert result.published
    assert rows(output)[0].value == value
    with ZipFile(source) as original, ZipFile(output) as published:
        assert published.read(extra) == original.read(extra)
        assert published.read(CHAPTER) == original.read(CHAPTER)
    assert path_digest(source) == before


def test_custom_property_allows_empty_value(book: Path) -> None:
    with ZipFile(book) as archive:
        sheet = Stylesheet(Package(archive), RESOURCE)
        first = next(sheet.inventory([]))
        sheet.edit(
            DeclarationEdit(
                operation="style.declaration_add",
                resource=RESOURCE,
                expected_sha256=first.expected_sha256,
                rule=first.rule_path[-1],
                index=first.index,
                css="--empty: ",
            )
        )
        row = next(sheet.inventory([]))
        assert (row.property, row.value) == ("--empty", "")


def test_shared_batch_readers(book: Path, tmp_path: Path) -> None:
    book = inventory_book(book, tmp_path)
    queries = [
        QueryOptions(kind="resources", include_digest=True),
        QueryOptions(kind="rules", resource=RESOURCE, limit=1),
        QueryOptions(kind="navigation"),
        QueryOptions(kind="style_inventory", resource=RESOURCE, selector="p.lead"),
        QueryOptions(kind="navigation", offset=1),
        QueryOptions(kind="rules", resource=RESOURCE, offset=1),
        QueryOptions(kind="fonts"),
        QueryOptions(kind="nodes", resource=CHAPTER),
        QueryOptions(kind="selector", resource=CHAPTER, selector="p.lead"),
        QueryOptions(kind="style_inventory", resource=CHAPTER),
        QueryOptions(kind="rules", resource=CHAPTER, path=[1, 3]),
    ]
    expected = [query_book(QueryRequest(source=str(book), **q.model_dump())) for q in queries]
    with (
        ZipFile(book) as archive,
        patch.object(document, "read_document", wraps=document.read_document) as read,
        patch.object(
            Package, "resources", autospec=True, side_effect=Package.resources
        ) as manifest,
        patch.object(css, "parse_stylesheet_bytes", wraps=css.parse_stylesheet_bytes) as parse,
        patch.object(
            navigation, "navigation_resources", wraps=navigation.navigation_resources
        ) as nav,
    ):
        actual = query_many(Package(archive), queries, source=str(book), sha256=path_digest(book))
    assert actual == expected
    assert (manifest.call_count, parse.call_count, nav.call_count) == (1, 1, 1)
    assert sum(call.args[1] == CHAPTER for call in read.call_args_list) == 1
