from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest

from epubkit.book.archive import path_digest, write_candidate
from epubkit.book.package import Package
from epubkit.engine import query_book
from epubkit.models import (
    DeclarationEdit,
    EditRequest,
    EPUBError,
    InlineDeclarationEdit,
    MediaContext,
    QueryRequest,
    RuleEdit,
    StyleCopyBetween,
    StyleDeclaration,
    StyleReplace,
)
from epubkit.tools.css.selectors import compile_static
from epubkit.tools.css.styles import Stylesheet
from epubkit.tools.css.syntax import (
    CASCADE_GROUPS,
    DEPENDENCY_GROUPS,
    GROUP_RULES,
    REFERENCE_GROUPS,
    css,
    parse_declarations,
    parse_rules,
    walk_rules,
)
from epubkit.transaction import execute
from epubkit.validation import validate

RESOURCE = "OPS/styles.css"
CHAPTER = "OPS/chapter.xhtml"
CONTAINER = (
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)
PACKAGE = (
    '<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'version="3.0" unique-identifier="uid" xml:lang="en">'
    '<metadata><dc:identifier id="uid">urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13</dc:identifier>'
    "<dc:title>Book</dc:title><dc:language>en</dc:language>"
    '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>'
    '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
    '<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="css" href="styles.css" media-type="text/css"/></manifest>'
    '<spine><itemref idref="chapter"/></spine></package>'
)
NAV = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
    'xml:lang="en" lang="en"><head><title>Contents</title></head><body>'
    '<nav epub:type="toc"><h1>Contents</h1><ol><li><a href="chapter.xhtml">Chapter</a></li>'
    "</ol></nav></body></html>"
)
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
    with ZipFile(source, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", PACKAGE)
        archive.writestr("OPS/nav.xhtml", NAV)
        archive.writestr(CHAPTER, XHTML)
        archive.writestr(RESOURCE, CSS)
    return source


def rows(book: Path) -> list[StyleDeclaration]:
    return query_book(
        QueryRequest(source=str(book), kind="styles", resource=RESOURCE)
    ).styles


def edit(row: StyleDeclaration, value: str, important: bool = False) -> StyleReplace:
    return StyleReplace(
        operation="style.replace",
        resource=row.resource,
        rule=row.rule,
        selector=row.selector,
        declaration=row.declaration,
        property=row.property,
        expected=row.value,
        expected_important=row.important,
        value=value,
        important=important,
    )


def plan(book: Path, output: Path, *operations: StyleReplace) -> EditRequest:
    return EditRequest(
        source=str(book),
        output=str(output),
        source_sha256=path_digest(book),
        operations=list(operations),
    )


def test_style_query(book: Path) -> None:
    result = query_book(
        QueryRequest(
            source=str(book),
            kind="styles",
            selector="p.lead",
            limit=2,
            include_digest=True,
        )
    )
    assert result.source_sha256 == path_digest(book)
    assert [(row.property, row.value) for row in result.styles] == [
        ("font-size", "1em"),
        ("color", "black"),
    ]
    assert result.next_offset == 2
    remaining = query_book(
        QueryRequest(
            source=str(book),
            kind="styles",
            selector="p.lead",
            offset=2,
        )
    )
    assert len(remaining.styles) == 1
    assert remaining.styles[0].important
    assert remaining.next_offset is None


@pytest.mark.parametrize(
    ("groups", "nested"),
    [
        (GROUP_RULES, {"media", "keyframes", "-webkit-keyframes"}),
        (REFERENCE_GROUPS, {"media", "starting-style"}),
        (CASCADE_GROUPS, {"media", "scope"}),
        (DEPENDENCY_GROUPS, {"media", "scope", "starting-style"}),
    ],
)
def test_css_group_traversal_policy(groups: set[str], nested: set[str]) -> None:
    names = ("media", "keyframes", "-webkit-keyframes", "scope", "starting-style")
    rules = css.parse_stylesheet(
        "".join(f"@{name} {{p {{color:red}}}}" for name in names)
    )
    rows = list(walk_rules(rules, groups))
    assert [address for _, address, _ in rows] == [
        (index, 0) if name in nested else (index,) for index, name in enumerate(names)
    ]


def test_static_selector_pseudo_policy() -> None:
    tokens = css.parse_component_value_list("p, p::before")
    compiled, complete = compile_static(tokens, {})
    assert len(compiled) == 1 and complete
    compiled, complete = compile_static(tokens, {}, reject_pseudo=True)
    assert len(compiled) == 1 and not complete


def test_static_selector(book: Path) -> None:
    result = query_book(
        QueryRequest(
            source=str(book),
            kind="selector",
            resource=CHAPTER,
            selector="body > p.lead",
            limit=1,
        )
    )
    assert result.selector_matches[0].id == "a"
    assert result.next_offset == 1
    remaining = query_book(
        QueryRequest(
            source=str(book),
            kind="selector",
            resource=CHAPTER,
            selector="body > p.lead",
            offset=1,
        )
    )
    assert len(remaining.selector_matches) == 1
    assert remaining.selector_matches[0].classes == ["lead"]
    assert remaining.next_offset is None


def assert_edit(book: Path, output: Path) -> None:
    declarations = rows(book)
    original = path_digest(book)
    result = execute(
        plan(
            book,
            output,
            edit(declarations[0], "1.1em"),
            edit(declarations[2], "1.4em", True),
        )
    )
    assert result.validated
    assert path_digest(book) == original
    changed = rows(output)
    assert [row.value for row in changed] == ["1.1em", "black", "1.4em", "0"]
    assert changed[2].important
    with ZipFile(output) as archive:
        data = archive.read(RESOURCE)
        assert b"/*keep*/" in data
        assert b"@media print { p { color: red; } }" in data
        assert archive.read(CHAPTER) == XHTML.encode()


@pytest.mark.epubcheck
def test_styles_with_epubcheck(book: Path, tmp_path: Path) -> None:
    accepted, report = validate(book)
    assert accepted, report
    assert_edit(book, tmp_path / "output.epub")


@pytest.mark.parametrize(
    "value", ["red; color: blue", "red !important", " ", "red } p { color: blue"]
)
def test_invalid_value(book: Path, tmp_path: Path, value: str) -> None:
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="Replacement"):
        execute(plan(book, output, edit(rows(book)[1], value)))
    assert not output.exists()


def test_stale_style_rolls_back(book: Path, tmp_path: Path) -> None:
    row = rows(book)[0]
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="declaration differs"):
        execute(plan(book, output, edit(row, "2em"), edit(row, "3em")))
    assert not output.exists()


def test_noop_style(book: Path, tmp_path: Path) -> None:
    row = rows(book)[0]
    output = tmp_path / "output.epub"
    result = execute(plan(book, output, edit(row, row.value, row.important)))
    assert not result.changed and not output.exists()


def test_reject_pseudo_element(book: Path) -> None:
    with pytest.raises(EPUBError, match="Pseudo-elements"):
        query_book(
            QueryRequest(source=str(book), kind="selector", selector="p::before")
        )


def test_mixed_css_batch(
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    with ZipFile(book) as archive:
        sheet = Stylesheet(Package(archive), RESOURCE)
        first = next(sheet.rows())
        replace = edit(first, "2em")
        sheet.replace(replace)
        add = DeclarationEdit(
            operation="style.declaration_add",
            resource=RESOURCE,
            expected_sha256=sheet.snapshot(),
            rule=first.rule,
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
    result = execute(
        EditRequest(
            source=str(book),
            output=str(output),
            source_sha256=path_digest(book),
            operations=[replace, add, rule],
        )
    )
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
    result = query_book(
        QueryRequest(source=str(source), kind="style_inventory", limit=100)
    )
    assert {row.origin for row in result.style_inventory} == {
        "external",
        "embedded",
        "inline",
    }
    inline = [row for row in result.style_inventory if row.origin == "inline"]
    assert [row.property for row in inline] == ["color", "font-size"]
    assert all(row.path == [2, 2] for row in inline)
    assert any(row.conditions == ["@media print"] for row in result.style_inventory)
    first = query_book(
        QueryRequest(source=str(source), kind="style_inventory", limit=1)
    )
    assert first.next_offset == 1
    second = query_book(
        QueryRequest(source=str(source), kind="style_inventory", offset=1, limit=1)
    )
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
        result = query_book(
            QueryRequest(source=str(source), kind="style_inventory", resource=CHAPTER)
        )
        row = next(
            row
            for row in result.style_inventory
            if row.origin == "inline" and row.property == name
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
        assert execute(
            EditRequest(
                source=str(source),
                output=str(output),
                source_sha256=path_digest(source),
                operations=[operation],
            )
        ).validated
        source = output
    result = query_book(
        QueryRequest(source=str(source), kind="style_inventory", resource=CHAPTER)
    )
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
        for row in query_book(
            QueryRequest(source=str(source), kind="style_inventory", resource=CHAPTER)
        ).style_inventory
        if row.origin == "inline"
    )
    assert row.path is not None
    output = tmp_path / "rejected.epub"
    with pytest.raises(EPUBError, match="digest" if stale else "one inline"):
        execute(
            EditRequest(
                source=str(source),
                output=str(output),
                source_sha256=original,
                operations=[
                    InlineDeclarationEdit(
                        operation="style.inline_replace",
                        resource=CHAPTER,
                        path=row.path,
                        expected_sha256="0" * 64 if stale else row.expected_sha256,
                        index=row.index,
                        css="color: red; color: blue",
                    )
                ],
            )
        )
    assert not output.exists() and path_digest(source) == original


def cascade_book(book: Path, tmp_path: Path, conditional: bool = False) -> Path:
    source = tmp_path / "cascade.epub"
    with ZipFile(book) as archive:
        chapter = (
            archive.read(CHAPTER)
            .replace(
                b"</head>",
                b"<style>p { color: blue; } #a { color: purple !important; }</style>"
                b"</head>",
            )
            .replace(b"<body>", b'<body style="font-family: serif;">')
            .replace(
                b'id="a" class="lead"',
                b'id="a" class="lead" style="color: green; font-size: 3em;"',
            )
        )
        sheet = b"p.lead { color: black; font-size: 2em !important; }"
        if conditional:
            sheet += b"@media print { p { color: red; } }"
        write_candidate(archive, source, {CHAPTER: chapter, RESOURCE: sheet})
    return source


@pytest.mark.parametrize(
    ("prop", "value", "origin", "depth"),
    [
        ("color", "purple", "embedded", 0),
        ("font-size", "2em", "external", 0),
        ("font-family", "serif", "inline", 1),
    ],
)
def test_static_cascade(
    book: Path, tmp_path: Path, prop: str, value: str, origin: str, depth: int
) -> None:
    source = cascade_book(book, tmp_path)
    result = query_book(
        QueryRequest(
            source=str(source),
            kind="style_cascade",
            resource=CHAPTER,
            path=[2, 2],
            style_property=prop,
        )
    )
    assert result.cascade is not None
    assert result.cascade.status == "authored_candidate"
    winner = result.cascade.winner
    assert winner is not None
    assert winner.declaration.value == value
    assert winner.declaration.origin == origin
    assert winner.inheritance_depth == depth
    assert not result.issues


def test_static_cascade_reports_conditions(book: Path, tmp_path: Path) -> None:
    source = cascade_book(book, tmp_path, conditional=True)
    result = query_book(
        QueryRequest(
            source=str(source),
            kind="style_cascade",
            resource=CHAPTER,
            path=[2, 2],
            style_property="color",
        )
    )
    assert result.cascade is not None and result.cascade.status == "partial"
    assert any("@media" in issue for issue in result.issues)
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value == "purple"


def test_cascade_inherited_candidate_paths(book: Path, tmp_path: Path) -> None:
    request = cascade_with_css(
        book, tmp_path, b"html { color: blue; } p { color: inherit; }"
    )
    result = query_book(request)
    assert result.cascade is not None
    assert result.cascade.resolved_value == "blue"
    assert result.cascade.winner is not None
    assert result.cascade.winner.matched_path == []
    assert result.cascade.winner.inheritance_depth == 2
    assert result.cascade_candidates[0].matched_path == request.path


def test_cascade_import_order_and_pagination(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "imported.epub"
    imported = "OPS/imported.css"
    with ZipFile(book) as archive:
        opf = archive.read("OPS/book.opf").replace(
            b"</manifest>",
            b'<item id="imported" href="imported.css" media-type="text/css"/>'
            b"</manifest>",
        )
        write_candidate(
            archive,
            source,
            {
                "OPS/book.opf": opf,
                RESOURCE: b'@import "imported.css"; p.lead { color: blue; }',
            },
            additions={imported: b"p.lead { color: red; }"},
        )
    request = QueryRequest(
        source=str(source),
        kind="style_cascade",
        resource=CHAPTER,
        path=[2, 2],
        style_property="color",
        limit=1,
    )
    first = query_book(request)
    second = query_book(request.model_copy(update={"offset": 1}))
    assert first.cascade is not None and first.cascade.status == "authored_candidate"
    assert first.cascade.winner is not None
    assert first.cascade.winner.declaration.value == "blue"
    assert first.cascade == second.cascade
    assert first.next_offset == 1 and second.next_offset is None
    assert second.cascade_candidates[0].declaration.resource == imported


def test_cascade_shorthand_is_partial(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "shorthand.epub"
    with ZipFile(book) as archive:
        write_candidate(
            archive,
            source,
            {RESOURCE: b"p.lead { font-size: 2em; font: menu; }"},
        )
    result = query_book(
        QueryRequest(
            source=str(source),
            kind="style_cascade",
            resource=CHAPTER,
            path=[2, 2],
            style_property="font-size",
        )
    )
    assert result.cascade is not None and result.cascade.status == "partial"
    assert any("Shorthand font" in issue for issue in result.issues)


def cascade_with_css(book: Path, tmp_path: Path, sheet: bytes) -> QueryRequest:
    source = tmp_path / "cascade-case.epub"
    with ZipFile(book) as archive:
        write_candidate(archive, source, {RESOURCE: sheet})
    return QueryRequest(
        source=str(source),
        kind="style_cascade",
        resource=CHAPTER,
        path=[2, 2],
        style_property="color",
    )


@pytest.mark.parametrize(
    ("sheet", "expected", "status"),
    [
        (
            (
                b'@namespace h "http://www.w3.org/1999/xhtml";'
                b"h|p:nth-child(2):not(.other) { color: red; }"
            ),
            "red",
            "authored_candidate",
        ),
        (
            (
                b'@namespace "http://www.w3.org/2000/svg";'
                b"p { color: red; } *|p:where(.lead) { color: blue; }"
            ),
            "blue",
            "authored_candidate",
        ),
        (
            b"p:hover, p.lead { color: red; }",
            "red",
            "partial",
        ),
        (
            b"p:is(:hover, .lead) { color: red; } p { color: black; }",
            "black",
            "partial",
        ),
        (
            b'p[title="x:y"], p:first-of-type { color: blue; }',
            "blue",
            "authored_candidate",
        ),
    ],
)
def test_cascade_static_selectors(
    book: Path, tmp_path: Path, sheet: bytes, expected: str, status: str
) -> None:
    result = query_book(cascade_with_css(book, tmp_path, sheet))
    assert result.cascade is not None and result.cascade.status == status
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value == expected


@pytest.mark.parametrize(
    ("context", "expected", "status"),
    [
        (None, "black", "partial"),
        (MediaContext(media_type="screen"), "black", "partial"),
        (MediaContext(media_type="print"), "black", "partial"),
    ],
)
def test_cascade_media_context(
    book: Path,
    tmp_path: Path,
    context: MediaContext | None,
    expected: str,
    status: str,
) -> None:
    request = cascade_with_css(
        book,
        tmp_path,
        b"p { color: black; } "
        b"@media screen and (min-width: 600px) { p.lead { color: red; } }",
    )
    result = query_book(request.model_copy(update={"media_context": context}))
    assert result.cascade is not None and result.cascade.status == status
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value == expected
    assert result.cascade.media_context == context
    conditional = next(
        row for row in result.cascade_candidates if row.declaration.value == "red"
    )
    assert conditional.precedence_unknown
    assert conditional.declaration.conditions == [
        "@media screen and (min-width: 600px)"
    ]
    assert len(conditional.declaration.rule_path) == 2


@pytest.mark.parametrize(
    ("sheet", "expected", "layer"),
    [
        (
            (
                b"@layer base, theme;"
                b"@layer theme { p { color: blue; } }"
                b"@layer base { #a { color: red; } }"
            ),
            "blue",
            "theme",
        ),
        (
            (
                b"@layer base, theme;"
                b"@layer theme { #a { color: blue !important; } }"
                b"@layer base { p { color: red !important; } }"
                b"#a { color: green !important; }"
            ),
            "red",
            "base",
        ),
        (
            (
                b"@layer base, theme;"
                b"@layer theme { #a { color: blue; } }"
                b"p { color: green; }"
            ),
            "green",
            None,
        ),
    ],
)
def test_cascade_layer_order(
    book: Path, tmp_path: Path, sheet: bytes, expected: str, layer: str | None
) -> None:
    result = query_book(cascade_with_css(book, tmp_path, sheet))
    assert result.cascade is not None
    assert result.cascade.status == "partial"
    matching = [
        row
        for row in result.cascade_candidates
        if row.declaration.value == expected and row.layer == layer
    ]
    assert matching and matching[0].precedence_unknown == (layer is not None)
    if result.cascade.winner is not None:
        assert result.cascade.winner.layer is None


def test_cascade_important_inline_over_layer(book: Path, tmp_path: Path) -> None:
    request = cascade_with_css(
        book, tmp_path, b"@layer base { #a { color: red !important; } }"
    )
    source = tmp_path / "inline-layer.epub"
    with ZipFile(request.source) as archive:
        chapter = archive.read(CHAPTER).replace(
            b'id="a" class="lead"',
            b'id="a" class="lead" style="color: blue !important"',
        )
        write_candidate(archive, source, {CHAPTER: chapter})
    result = query_book(request.model_copy(update={"source": str(source)}))
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.origin == "inline"
    assert result.cascade.winner.declaration.value == "blue"


@pytest.mark.parametrize(
    ("sheet", "expected", "layer"),
    [
        (
            (
                b"@layer outer { @layer inner { #a { color: red; } } "
                b"p { color: blue; } }"
            ),
            "blue",
            "outer",
        ),
        (
            (
                b"@layer outer { @layer inner { p { color: red !important; } } "
                b"#a { color: blue !important; } }"
            ),
            "red",
            "outer.inner",
        ),
        (
            (
                b"@layer outer.inner, outer.theme;"
                b"@layer outer.theme { p { color: blue; } }"
                b"@layer outer.inner { #a { color: red; } }"
            ),
            "blue",
            "outer.theme",
        ),
        (
            b"@layer { #a { color: red; } } @layer { p { color: blue; } }",
            "blue",
            "<anonymous>",
        ),
        (
            (
                b"@layer base { @layer theme { #a { color: red; } } }"
                b"@layer later { p { color: blue; } }"
            ),
            "blue",
            "later",
        ),
    ],
)
def test_cascade_nested_and_anonymous_layers(
    book: Path, tmp_path: Path, sheet: bytes, expected: str, layer: str
) -> None:
    result = query_book(cascade_with_css(book, tmp_path, sheet))
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.winner is None
    assert any(
        row.declaration.value == expected
        and row.layer == layer
        and row.precedence_unknown
        for row in result.cascade_candidates
    )


@pytest.mark.parametrize(
    ("sheet", "context", "status", "conditional"),
    [
        (
            b"@media all and (orientation: portrait) { p { color: red; } }",
            MediaContext(media_type="screen"),
            "partial",
            True,
        ),
        (
            (
                b"@media print, screen and (prefers-color-scheme: dark) "
                b"{ p { color: red; } }"
            ),
            MediaContext(media_type="screen"),
            "partial",
            True,
        ),
        (
            b"@media handheld { p { color: red; } }",
            MediaContext(media_type="screen"),
            "authored_candidate",
            False,
        ),
        (
            b"p::before, p:hover::after { color: red; }",
            None,
            "authored_candidate",
            False,
        ),
    ],
)
def test_cascade_media_features_and_pseudo_elements(
    book: Path,
    tmp_path: Path,
    sheet: bytes,
    context: MediaContext | None,
    status: str,
    conditional: bool,
) -> None:
    request = cascade_with_css(book, tmp_path, b"p { color: black; }" + sheet)
    result = query_book(request.model_copy(update={"media_context": context}))
    assert result.cascade is not None and result.cascade.status == status
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value == "black"
    assert (
        any(row.precedence_unknown for row in result.cascade_candidates) == conditional
    )


def test_cascade_conditional_import(book: Path, tmp_path: Path) -> None:
    source = tmp_path / "conditional-import.epub"
    imported = "OPS/imported.css"
    with ZipFile(book) as archive:
        opf = archive.read("OPS/book.opf").replace(
            b"</manifest>",
            b'<item id="imported" href="imported.css" media-type="text/css"/>'
            b"</manifest>",
        )
        write_candidate(
            archive,
            source,
            {
                "OPS/book.opf": opf,
                RESOURCE: b'@import "imported.css" screen; p { color: black; }',
            },
            additions={imported: b"#a { color: red; }"},
        )
    request = QueryRequest(
        source=str(source),
        kind="style_cascade",
        resource=CHAPTER,
        path=[2, 2],
        style_property="color",
        media_context=MediaContext(media_type="screen"),
    )
    result = query_book(request)
    assert result.cascade is not None and result.cascade.status == "authored_candidate"
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value == "red"
    assert result.cascade.winner.declaration.resource == imported
    printed = query_book(
        request.model_copy(update={"media_context": MediaContext(media_type="print")})
    )
    assert printed.cascade is not None and printed.cascade.winner is not None
    assert printed.cascade.winner.declaration.value == "black"


@pytest.mark.parametrize(
    "prop",
    ["font-size", "font-family", "font-style", "font-weight", "line-height"],
)
def test_cascade_font_shorthand(book: Path, tmp_path: Path, prop: str) -> None:
    request = cascade_with_css(
        book, tmp_path, b'p { font: italic 700 1.5em/1.4 "Book Serif", serif; }'
    )
    result = query_book(request.model_copy(update={"style_property": prop}))
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.property == "font"
    assert (
        result.cascade.winner.declaration.value
        == 'italic 700 1.5em/1.4 "Book Serif", serif'
    )
    assert result.cascade.resolved_value is None


@pytest.mark.parametrize(
    ("prop", "sheet", "shorthand", "value"),
    [
        ("background-color", b"p { background: #abc; }", "background", "#abc"),
        ("background-color", b"p { background: none; }", "background", "none"),
        (
            "font-weight",
            b"p { font-weight: bold; font: 1em serif; }",
            "font",
            "1em serif",
        ),
        ("color", b"p { color: red; all: initial; }", "all", "initial"),
    ],
)
def test_cascade_shorthand_resets(
    book: Path, tmp_path: Path, prop: str, sheet: bytes, shorthand: str, value: str
) -> None:
    request = cascade_with_css(book, tmp_path, sheet)
    result = query_book(request.model_copy(update={"style_property": prop}))
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.property == shorthand
    assert result.cascade.winner.declaration.value == value
    assert result.cascade.resolved_value is None


@pytest.mark.parametrize(
    ("sheet", "dependencies"),
    [
        (b"body { --ink: red; } p { color: var(--ink); }", ["--ink"]),
        (b"p { --ink: blue; --Ink: red; color: var(--Ink); }", ["--Ink"]),
        (
            b"p { --ink: red !important; --ink: blue; color: var(--ink); }",
            ["--ink"],
        ),
        (
            b"p { color: var(--missing, var(--other, red)); }",
            ["--missing", "--other"],
        ),
        (b"p { --a: var(--b); --b: var(--a); color: var(--a, red); }", ["--a"]),
        (
            (
                b"body { --base: red; --ink: var(--base); }"
                b"p { --base: blue; color: var(--ink); }"
            ),
            ["--ink"],
        ),
        (b"body { --ink: red; color: var(--ink); } p { --ink: blue; }", ["--ink"]),
        (
            b"body { --ink: red; } p { --ink: initial; color: var(--ink, blue); }",
            ["--ink"],
        ),
    ],
)
def test_cascade_custom_properties(
    book: Path, tmp_path: Path, sheet: bytes, dependencies: list[str]
) -> None:
    request = cascade_with_css(book, tmp_path, sheet)
    result = query_book(request)
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.resolved_value is None
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value.startswith("var(")
    assert result.cascade.winner.variable_dependencies == dependencies
    inventory = query_book(
        QueryRequest(source=request.source, kind="style_inventory", limit=100)
    )
    assert any(row.value.startswith("var(") for row in inventory.style_inventory)


def test_cascade_unresolved_variable(book: Path, tmp_path: Path) -> None:
    result = query_book(
        cascade_with_css(book, tmp_path, b"p { color: red; color: var(--missing); }")
    )
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.resolved_value is None
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value == "var(--missing)"
    assert result.cascade.winner.variable_dependencies == ["--missing"]
    assert any(row.declaration.value == "red" for row in result.cascade_candidates)


def test_cascade_variable_shorthand(book: Path, tmp_path: Path) -> None:
    request = cascade_with_css(
        book, tmp_path, b"body { --type: italic 2em serif; } p { font: var(--type); }"
    )
    result = query_book(request.model_copy(update={"style_property": "font-size"}))
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.resolved_value is None
    assert result.cascade.winner is not None
    assert result.cascade.winner.declaration.value == "var(--type)"
    assert result.cascade.winner.variable_dependencies == ["--type"]


def test_cascade_cycles_remain_authored(book: Path, tmp_path: Path) -> None:
    result = query_book(
        cascade_with_css(
            book,
            tmp_path,
            b"p { --a: var(--b); --b: var(--a, var(--c)); "
            b"--c: var(--b, blue); color: var(--c, red); }",
        )
    )
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.resolved_value is None
    assert result.cascade.winner is not None
    assert result.cascade.winner.variable_dependencies == ["--c"]


def test_cascade_variable_layer_precedence(book: Path, tmp_path: Path) -> None:
    result = query_book(
        cascade_with_css(
            book,
            tmp_path,
            b"@layer base, theme; "
            b"@layer base { p { --ink: red !important; } } "
            b"@layer theme { #a { --ink: blue !important; } } "
            b"p { color: var(--ink); }",
        )
    )
    assert result.cascade is not None and result.cascade.status == "partial"
    assert result.cascade.resolved_value is None
    assert result.cascade.winner is not None
    assert result.cascade.winner.variable_dependencies == ["--ink"]


@pytest.mark.epubcheck
def test_embedded_rule_crud(book: Path, tmp_path: Path) -> None:
    source = inventory_book(book, tmp_path)
    original = path_digest(source)
    result = query_book(
        QueryRequest(source=str(source), kind="style_inventory", resource=CHAPTER)
    )
    row = next(row for row in result.style_inventory if row.origin == "embedded")
    assert row.path is not None
    path = row.path
    for action, operation in [
        ("replace", "style.declaration_replace"),
        ("add", "style.rule_add"),
        ("remove", "style.rule_remove"),
    ]:
        rules = query_book(
            QueryRequest(source=str(source), kind="rules", resource=CHAPTER, path=path)
        )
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
        assert execute(
            EditRequest(
                source=str(source),
                output=str(output),
                source_sha256=path_digest(source),
                operations=[edit],
            )
        ).validated
        source = output
    with ZipFile(source) as archive:
        assert b"color: purple" in archive.read(CHAPTER)
        assert b"h1 { color: red;" not in archive.read(CHAPTER)
        assert archive.read(RESOURCE) == CSS.encode()
    assert path_digest(tmp_path / "inventory.epub") == original


def test_style_dependencies(book: Path, tmp_path: Path) -> None:
    request = cascade_with_css(
        book,
        tmp_path,
        b"p.lead { color: red; } .absent { color: blue; } "
        b"p:hover { color: green; } p::before { content: 'x'; } "
        b"@media print { #a { color: black; } }",
    )
    request = QueryRequest(
        source=request.source, kind="style_dependencies", resource=RESOURCE
    )
    result = query_book(request)
    rows = result.style_dependencies
    assert [row.status for row in rows] == [
        "matched",
        "unmatched",
        "partial",
        "partial",
        "matched",
    ]
    assert rows[0].documents == [CHAPTER]
    assert rows[0].match_count == 2
    assert rows[0].examples[0].path == [2, 2]
    assert rows[4].conditions == ["@media print"]
    assert rows[2].issues and rows[3].issues
    assert not rows[0].issues
    assert query_book(request.model_copy(update={"limit": 1})).next_offset == 1
    page = query_book(request.model_copy(update={"offset": 1, "limit": 1}))
    assert page.style_dependencies == rows[1:2]
    inventory = query_book(request.model_copy(update={"kind": "style_inventory"}))
    assert [(row.rule_path, row.conditions) for row in inventory.style_inventory] == [
        (row.rule_path, row.conditions) for row in rows
    ]


def test_embedded_dependencies(book: Path, tmp_path: Path) -> None:
    source = inventory_book(book, tmp_path)
    inventory = query_book(
        QueryRequest(source=str(source), kind="style_inventory", resource=CHAPTER)
    )
    row = next(row for row in inventory.style_inventory if row.origin == "embedded")
    result = query_book(
        QueryRequest(
            source=str(source),
            kind="style_dependencies",
            resource=CHAPTER,
            path=row.path,
        )
    )
    assert result.style_dependencies[0].documents == [CHAPTER]
    assert result.style_dependencies[0].match_count == 3


@pytest.mark.parametrize("attached", [False, True])
def test_dependency_import_scope(book: Path, tmp_path: Path, attached: bool) -> None:
    source = tmp_path / "dependency-import.epub"
    imported = "OPS/imported.css"
    with ZipFile(book) as archive:
        opf = archive.read("OPS/book.opf").replace(
            b"</manifest>",
            b'<item id="imported" href="imported.css" media-type="text/css"/>'
            b"</manifest>",
        )
        write_candidate(
            archive,
            source,
            {
                "OPS/book.opf": opf,
                RESOURCE: b'@import "imported.css";' if attached else b"",
            },
            additions={imported: b"p.lead { color: red; }"},
        )
    result = query_book(
        QueryRequest(source=str(source), kind="style_dependencies", resource=imported)
    )
    row = result.style_dependencies[0]
    assert row.status == ("matched" if attached else "unlinked")
    assert row.documents == ([CHAPTER] if attached else [])
    assert row.match_count == (2 if attached else 0)


def test_embedded_rule_stale_digest(book: Path, tmp_path: Path) -> None:
    source = inventory_book(book, tmp_path)
    original = path_digest(source)
    result = query_book(
        QueryRequest(source=str(source), kind="style_inventory", resource=CHAPTER)
    )
    row = next(row for row in result.style_inventory if row.origin == "embedded")
    output = tmp_path / "rejected-embedded.epub"
    with pytest.raises(EPUBError, match="node digest"):
        execute(
            EditRequest(
                source=str(source),
                output=str(output),
                source_sha256=original,
                operations=[
                    RuleEdit(
                        operation="style.rule_remove",
                        resource=CHAPTER,
                        path=row.path,
                        expected_sha256="0" * 64,
                        index=row.rule_path[-1],
                    )
                ],
            )
        )
    assert not output.exists() and path_digest(source) == original


@pytest.mark.parametrize(
    ("layer_clause", "expected_layer"),
    [("layer(base)", "base"), ("layer", "<anonymous>")],
)
def test_cascade_import_layer(
    book: Path, tmp_path: Path, layer_clause: str, expected_layer: str
) -> None:
    source = tmp_path / "layer-import.epub"
    imported = "OPS/imported.css"
    with ZipFile(book) as archive:
        opf = archive.read("OPS/book.opf").replace(
            b"</manifest>",
            b'<item id="imported" href="imported.css" media-type="text/css"/>'
            b"</manifest>",
        )
        write_candidate(
            archive,
            source,
            {
                "OPS/book.opf": opf,
                RESOURCE: (
                    f'@import "imported.css" {layer_clause}; '
                    "p { color: blue !important; }"
                ).encode(),
            },
            additions={imported: b"p { color: red !important; }"},
        )
    result = query_book(
        QueryRequest(
            source=str(source),
            kind="style_cascade",
            resource=CHAPTER,
            path=[2, 2],
            style_property="color",
        )
    )
    assert result.cascade is not None and result.cascade.status == "partial"
    row = next(
        row for row in result.cascade_candidates if row.declaration.resource == imported
    )
    assert row.layer == expected_layer and row.precedence_unknown
    assert row.declaration.value == "red"
    assert result.cascade.resolved_value == "blue"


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
            b"</ol>",
            b'<li><a href="parts/second.xhtml">Second</a></li></ol>',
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
            source=str(source),
            kind="nodes",
            resource=resource,
            path=path,
            node_scope="head",
        )
        return query_book(request).nodes[0].sha256

    return EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source),
        operations=[
            StyleCopyBetween(
                operation="style.copy_between",
                resource=CHAPTER,
                path=path,
                expected_sha256=digest(CHAPTER, path),
                destination=destination,
                head_sha256="0" * 64 if stale else digest(destination, [1]),
                position=1,
            )
        ],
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
    book: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, unsafe: bool
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = tmp_path / "linked.epub"
    chapter = XHTML.replace(
        "</body>", '<p><a href="https://example.org/">Link</a></p></body>'
    )
    with ZipFile(book) as archive:
        write_candidate(archive, source, {CHAPTER: chapter.encode()})
    with ZipFile(source) as archive:
        sheet = Stylesheet(Package(archive), RESOURCE)
        parent = next(
            index for index, rule in enumerate(sheet.rules) if rule.type == "at-rule"
        )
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
    request = EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source),
        operations=[operation],
    )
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
    snapshot = query_book(
        QueryRequest(source=str(book), kind="rules", resource=RESOURCE)
    ).stylesheet_sha256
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
    book: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    property_name: str,
    value: str,
    unsafe: bool,
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = tmp_path / "value.epub"
    with ZipFile(book) as archive:
        write_candidate(
            archive, source, {RESOURCE: b"p { background-image: none; color: black; }"}
        )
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
        assert (
            next(row.value for row in rows(output) if row.property == property_name)
            == value
        )
    assert path_digest(source) == request.source_sha256


@pytest.mark.parametrize("value", ["rgb(20, 30, 40)", "var(--ink, hsl(0, 0%, 20%))"])
@pytest.mark.parametrize("declaration_edit", [False, True])
def test_functional_color_edit_preserves_unscanned_member(
    book: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    value: str,
    declaration_edit: bool,
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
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
    operation: StyleReplace | DeclarationEdit
    if declaration_edit:
        with ZipFile(source) as archive:
            expected_sha256 = Stylesheet(Package(archive), RESOURCE).snapshot()
        operation = DeclarationEdit(
            operation="style.declaration_replace",
            resource=RESOURCE,
            expected_sha256=expected_sha256,
            rule=row.rule,
            index=row.declaration,
            css=f"color: {value}",
        )
    else:
        operation = edit(row, value)
    output = tmp_path / "edited.epub"
    before = path_digest(source)
    result = execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=before,
            operations=[operation],
        )
    )
    assert result.published
    assert rows(output)[0].value == value
    with ZipFile(source) as original, ZipFile(output) as published:
        assert published.read(extra) == original.read(extra)
        assert published.read(CHAPTER) == original.read(CHAPTER)
    assert path_digest(source) == before
