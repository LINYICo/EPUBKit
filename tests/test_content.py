import json
from pathlib import Path
from typing import Any
from zipfile import ZIP_STORED, ZipFile

import pytest
from typer.testing import CliRunner

from epubkit.book.archive import path_digest
from epubkit.book.package import Package, etree
from epubkit.cli import app
from epubkit.engine import query_batch, query_book, query_many
from epubkit.models import (
    EditRequest,
    EPUBError,
    QueryRequest,
    QueryResult,
    TextLocation,
    TextMatch,
    TextRangeReplace,
    TextReplace,
)
from epubkit.models.query import BatchQuery, QueryOptions
from epubkit.tools.content.document import (
    element_path,
    eligible,
    node_sha256,
    parse_document,
    query_document_matches,
    slot_digest,
)
from epubkit.transaction import execute

CONTAINER = (
    b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    b'<rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>'
)
PACKAGE = (
    '<package xmlns="http://www.idpf.org/2007/opf" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0">'
    '<metadata><dc:title>Book</dc:title><dc:language>en</dc:language><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>'
    '<manifest><item id="one" href="Text/one.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="two" href="Text/two.xhtml" media-type="application/xhtml+xml"/></manifest>'
    '<spine><itemref idref="one"/><itemref idref="two"/></spine></package>'
)
CHAPTER = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
    '"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
    '<html xmlns="http://www.w3.org/1999/xhtml">'
    "<head><title>猫</title><style>猫</style></head>"
    '<body><p id="p1">猫猫<em>猫</em>猫 &amp; dog</p>'
    "<script>猫</script><p>Other</p></body></html>"
)
SECOND = (
    '<html xmlns="http://www.w3.org/1999/xhtml">'
    "<head><title>Two</title></head><body><p>猫</p></body></html>"
)
RESOURCE = "OPS/Text/one.xhtml"


@pytest.fixture
def publication(tmp_path: Path) -> Path:
    source = tmp_path / "source.epub"
    with ZipFile(source, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", PACKAGE)
        archive.writestr(RESOURCE, CHAPTER)
        archive.writestr("OPS/Text/two.xhtml", SECOND)
    return source


def find(source: Path, text: str = "猫", **kwargs: object) -> QueryResult:
    return query_book(
        QueryRequest.model_validate(
            {
                "source": str(source),
                "text": text,
                **kwargs,
            }
        )
    )


def operation(match: TextMatch, value: str) -> TextReplace:
    return TextReplace(
        operation="content.replace_text",
        target=match.target,
        slot_sha256=match.slot_sha256,
        offset=match.offset,
        expected=match.expected,
        value=value,
    )


def test_query_pagination_and_order(publication: Path) -> None:
    first = find(publication, limit=2, include_digest=True)
    assert first.source_sha256 == path_digest(publication)
    assert first.next_offset == 2
    assert [match.offset for match in first.matches] == [0, 1]
    second = find(publication, offset=2, limit=2)
    assert second.next_offset == 4
    assert [match.target.slot for match in second.matches] == ["text", "tail"]
    final = find(publication, offset=4, limit=2)
    assert final.next_offset is None
    assert len(final.matches) == 1
    assert final.matches[0].target.resource == "OPS/Text/two.xhtml"
    assert len(find(publication, resource=RESOURCE).matches) == 4


def test_manifest_listing(publication: Path) -> None:
    result = query_book(QueryRequest(source=str(publication), limit=1))
    assert result.documents[0].resource == RESOURCE
    assert result.next_offset == 1
    with pytest.raises(EPUBError, match="declared XHTML"):
        query_book(QueryRequest(source=str(publication), resource="OPS/book.opf"))


def test_batch_preserves_markup_and_other_resources(
    publication: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    matches = find(publication, resource=RESOURCE).matches
    before = path_digest(publication)
    output = tmp_path / "output.epub"
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    result = execute(
        EditRequest(
            source=str(publication),
            output=str(output),
            source_sha256=before,
            operations=[
                operation(matches[0], "bird"),
                operation(matches[2], "<literal>"),
                operation(matches[3], ""),
            ],
        )
    )
    assert result.validated
    assert (
        len([change for change in result.changes if change.field != "dcterms:modified"])
        == 3
    )
    assert path_digest(publication) == before
    with ZipFile(output) as archive:
        data = archive.read(RESOURCE)
        assert b"<!DOCTYPE html PUBLIC" in data
        assert b"&lt;literal&gt;" in data
        assert b'version="3.0"' in archive.read("OPS/book.opf")
        assert archive.read("OPS/Text/two.xhtml") == SECOND.encode()
        root = etree.fromstring(
            data, etree.XMLParser(resolve_entities=False, no_network=True)
        )
        ns = {"h": "http://www.w3.org/1999/xhtml"}
        paragraph = root.xpath("//h:p[@id='p1']", namespaces=ns)[0]
        assert paragraph.text == "bird猫"
        assert paragraph[0].text == "<literal>"
        assert paragraph[0].tail == " & dog"
        assert root.xpath("//h:script", namespaces=ns)[0].text == "猫"


def test_stale_slot_aborts_entire_batch(publication: Path, tmp_path: Path) -> None:
    matches = find(publication, resource=RESOURCE).matches
    output = tmp_path / "output.epub"
    before = path_digest(publication)
    with pytest.raises(EPUBError, match="Text slot digest"):
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=before,
                operations=[
                    operation(matches[0], "bird"),
                    operation(matches[1], "dog"),
                ],
            )
        )
    assert not output.exists()
    assert path_digest(publication) == before


def test_current_slot_allows_sequential_edit(
    publication: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    matches = find(publication, resource=RESOURCE).matches
    output = tmp_path / "output.epub"
    updated = operation(matches[1], "dog").model_copy(
        update={
            "slot_sha256": slot_digest("bird猫"),
            "offset": 4,
        }
    )
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    execute(
        EditRequest(
            source=str(publication),
            output=str(output),
            source_sha256=path_digest(publication),
            operations=[operation(matches[0], "bird"), updated],
        )
    )
    assert len(find(output, text="birddog", resource=RESOURCE).matches) == 1


def test_reject_script_location(publication: Path, tmp_path: Path) -> None:
    match = find(publication, resource=RESOURCE).matches[0]
    target = match.target.model_copy(update={"path": [2, 2], "slot": "text"})
    output = tmp_path / "output.epub"
    with pytest.raises(EPUBError, match="outside editable"):
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=path_digest(publication),
                operations=[
                    TextReplace(
                        operation="content.replace_text",
                        target=target,
                        slot_sha256=slot_digest("猫"),
                        offset=0,
                        expected="猫",
                        value="bad",
                    )
                ],
            )
        )
    assert not output.exists()


def test_cli_query(publication: Path, tmp_path: Path) -> None:
    request = tmp_path / "query.json"
    request.write_text(
        json.dumps({"source": str(publication), "text": "猫"}), encoding="utf-8"
    )
    result = CliRunner().invoke(app, ["query", str(request)])
    assert result.exit_code == 0, result.output
    assert len(json.loads(result.output)["matches"]) == 5


def test_unsafe_dtd_rejected(publication: Path) -> None:
    bad = (
        '<!DOCTYPE html [<!ENTITY custom SYSTEM "file:///etc/passwd">]>'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        "<head><title>Unsafe</title></head><body><p>&custom;</p></body></html>"
    )
    with ZipFile(publication) as source:
        entries = [(info, source.read(info)) for info in source.infolist()]
    with ZipFile(publication, "w") as target:
        for info, data in entries:
            target.writestr(info, bad.encode() if info.filename == RESOURCE else data)
    with pytest.raises(EPUBError, match="Unsupported DTD"):
        find(publication, resource=RESOURCE)


def test_noop_text_edit(publication: Path, tmp_path: Path) -> None:
    output = tmp_path / "output.epub"
    match = find(publication, resource=RESOURCE).matches[0]
    result = execute(
        EditRequest(
            source=str(publication),
            output=str(output),
            source_sha256=path_digest(publication),
            operations=[operation(match, match.expected)],
        )
    )
    assert not result.changed
    assert not result.validated
    assert not output.exists()


def range_operation(publication: Path) -> TextRangeReplace:
    with ZipFile(publication) as archive:
        root = etree.fromstring(
            archive.read(RESOURCE),
            etree.XMLParser(resolve_entities=False, no_network=True),
        )
    paragraph = root.xpath("//*[local-name()='p' and @id='p1']")[0]
    return TextRangeReplace(
        operation="content.replace_range",
        resource=RESOURCE,
        container_path=[2, 1],
        expected_sha256=node_sha256(paragraph),
        start=TextLocation(resource=RESOURCE, path=[2, 1], slot="text"),
        start_offset=1,
        end=TextLocation(resource=RESOURCE, path=[2, 1, 1], slot="tail"),
        end_offset=1,
        expected="猫猫猫",
        value="bird",
    )


def test_cross_node_text_range(
    publication: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    original = path_digest(publication)
    output = tmp_path / "range.epub"
    result = execute(
        EditRequest(
            source=str(publication),
            output=str(output),
            source_sha256=original,
            operations=[range_operation(publication)],
        )
    )
    assert result.validated and path_digest(publication) == original
    with ZipFile(output) as archive:
        root = etree.fromstring(
            archive.read(RESOURCE),
            etree.XMLParser(resolve_entities=False, no_network=True),
        )
        paragraph = root.xpath("//*[local-name()='p' and @id='p1']")[0]
        assert "".join(paragraph.itertext()) == "猫bird & dog"
        assert paragraph[0].tag.endswith("}em")
        assert not paragraph[0].text
        assert paragraph[0].tail == " & dog"
        assert archive.read("OPS/Text/two.xhtml") == SECOND.encode()


@pytest.mark.parametrize(
    ("updates", "message"),
    [
        ({"expected_sha256": "0" * 64}, "container digest"),
        ({"expected": "different"}, "expected value"),
        ({"end_offset": 999}, "boundaries"),
    ],
)
def test_cross_node_text_range_rejects_stale(
    publication: Path, tmp_path: Path, updates: dict[str, object], message: str
) -> None:
    output = tmp_path / "range.epub"
    original = path_digest(publication)
    with pytest.raises(EPUBError, match=message):
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=original,
                operations=[range_operation(publication).model_copy(update=updates)],
            )
        )
    assert not output.exists() and path_digest(publication) == original


@pytest.mark.parametrize(
    "query",
    [
        QueryRequest(source="missing.epub", kind="spine", resource="book.opf"),
        QueryRequest(source="missing.epub", kind="nodes", text="text"),
        QueryRequest(source="missing.epub", kind="metadata", byte_offset=1),
        QueryRequest(source="missing.epub", kind="fonts", selector="p"),
        QueryRequest(source="missing.epub", kind="nodes"),
        QueryRequest(source="missing.epub", kind="rules"),
        QueryRequest(source="missing.epub", kind="selector"),
    ],
    ids=[
        "spine-resource",
        "node-text",
        "metadata-bytes",
        "font-selector",
        "node-resource",
        "rule-resource",
        "selector-required",
    ],
)
def test_query_rejects_invalid_parameters_before_io(
    tmp_path: Path, query: QueryRequest
) -> None:
    query = query.model_copy(update={"source": str(tmp_path / "missing.epub")})
    with pytest.raises(EPUBError) as error:
        query_book(query)
    assert error.value.code == "INVALID_QUERY"


@pytest.mark.parametrize("needle", ["猫", "猫猫", "é", "absent"])
@pytest.mark.parametrize("offset", [0, 1, 3, 17, 1000])
def test_search_matches_legacy_traversal(needle: str, offset: int) -> None:
    body = (
        "<p>猫猫<em>猫</em>猫<!--猫-->猫<?test 猫?>猫"
        "<script>猫<span>猫</span></script>猫"
        '<svg xmlns="http://www.w3.org/2000/svg"><text>猫</text></svg>猫'
        "<span>é猫猫</span>猫</p>"
    )
    raw = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>猫</title></head>'
        "<body>" + body * 8 + "</body></html>"
    ).encode()
    tree = parse_document(raw)
    expected = []
    root = tree.getroot().find("{http://www.w3.org/1999/xhtml}body")
    for event, node in etree.iterwalk(root, events=("start", "end")):
        if not isinstance(node.tag, str):
            continue
        if event == "start" and node.text and eligible(node):
            slot, value = "text", node.text
        elif (
            event == "end"
            and node is not root
            and node.tail
            and eligible(node.getparent())
        ):
            slot, value = "tail", node.tail
        else:
            continue
        start = 0
        while (position := value.find(needle, start)) != -1:
            start = position + len(needle)
            expected.append(
                TextMatch(
                    target=TextLocation.model_validate(
                        {"resource": RESOURCE, "path": element_path(node), "slot": slot}
                    ),
                    slot_sha256=slot_digest(value),
                    offset=position,
                    expected=needle,
                    context=value[max(0, position - 80) : start + 80],
                )
            )
    request = QueryRequest(source="test", text=needle, offset=offset, limit=5)
    result = query_document_matches([(RESOURCE, tree)], request)
    assert result.matches == expected[offset : offset + 5]
    assert result.next_offset == (offset + 5 if len(expected) > offset + 5 else None)


def test_search_wide_document_and_large_slot() -> None:
    raw = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><body>'
        + "<p>other</p>" * 3000
        + "<p>"
        + "猫" * 10000
        + "</p></body></html>"
    ).encode()
    tree = parse_document(raw)
    result = query_document_matches(
        [(RESOURCE, tree)],
        QueryRequest(source="test", text="猫猫", offset=4998, limit=2),
    )
    assert [match.offset for match in result.matches] == [9996, 9998]
    assert all(match.target.path == [1, 3001] for match in result.matches)
    assert result.next_offset is None


def test_batch_query_matches_single_queries_and_reuses_document(
    publication: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from epubkit.tools.content import document

    calls: list[str] = []
    original = document.read_document

    def read(package: Any, resource: str, parser: Any = None) -> Any:
        calls.append(resource)
        return original(package, resource, parser)

    monkeypatch.setattr(document, "read_document", read)
    queries = [
        QueryOptions(resource=RESOURCE, text="猫"),
        QueryOptions(resource=RESOURCE, kind="nodes"),
        QueryOptions(resource=RESOURCE, text="Other"),
    ]
    result = query_batch(
        BatchQuery(operation="query.batch", source=str(publication), queries=queries)
    )
    assert calls == [RESOURCE]
    assert result["source_sha256"] == path_digest(publication)
    assert result["results"] == [
        query_book(
            QueryRequest(source=str(publication), **options.model_dump())
        ).model_dump()
        for options in queries
    ]


def test_batch_query_stale_digest_and_query_index(publication: Path) -> None:
    queries = [QueryOptions(kind="spine"), QueryOptions(kind="nodes")]
    request = BatchQuery(
        operation="query.batch",
        source=str(publication),
        source_sha256="0" * 64,
        queries=queries,
    )
    with pytest.raises(EPUBError) as stale:
        query_batch(request)
    assert stale.value.code == "STALE_SOURCE"
    request.source_sha256 = path_digest(publication)
    with pytest.raises(EPUBError) as invalid:
        query_batch(request)
    assert invalid.value.details == {"query_index": 1}


def test_operation_failure_reports_staged_actual(
    publication: Path, tmp_path: Path
) -> None:
    match = find(publication, resource=RESOURCE).matches[0]
    output = tmp_path / "failed.epub"
    source_digest = path_digest(publication)
    with pytest.raises(EPUBError) as failure:
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=source_digest,
                operations=[operation(match, "A"), operation(match, "B")],
            )
        )
    details = failure.value.details
    assert details is not None
    assert details["operation_index"] == 1
    assert details["operation"] == "content.replace_text"
    expected, actual = details["expected"], details["actual"]
    assert isinstance(expected, dict) and isinstance(actual, dict)
    assert expected["expected"] == "猫"
    assert actual["expected"] == "A"
    recovery = details["recovery"]
    assert isinstance(recovery, dict)
    assert recovery["source_kind"] == "epub"
    assert recovery["prefix_count"] == 1
    assert recovery["queries"] == [
        {"kind": "nodes", "resource": RESOURCE, "path": match.target.path},
        {"kind": "content", "resource": RESOURCE, "text": match.expected},
    ]
    assert not output.exists()
    assert path_digest(publication) == source_digest


@pytest.mark.parametrize("binding", [0, 1])
def test_staged_text_digest_binding(
    publication: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, binding: int
) -> None:
    matches = find(publication, resource=RESOURCE).matches
    output = tmp_path / "output.epub"
    before = path_digest(publication)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    dependent = TextReplace.model_validate(
        {
            **operation(matches[1], "dog").model_dump(),
            "slot_sha256": {"operation_index": binding},
            "offset": 4,
        }
    )
    request = EditRequest(
        source=str(publication),
        output=str(output),
        source_sha256=before,
        operations=[operation(matches[0], "bird"), dependent],
    )
    if binding == 0:
        result = execute(request)
        assert result.validated
        assert len(find(output, text="birddog", resource=RESOURCE).matches) == 1
    else:
        with pytest.raises(EPUBError, match="earlier text edit") as failure:
            execute(request)
        assert failure.value.details is not None
        assert failure.value.details["operation_index"] == 1
        assert not output.exists()
    assert path_digest(publication) == before


def test_staged_text_digest_rejects_other_slot(
    publication: Path, tmp_path: Path
) -> None:
    matches = find(publication, resource=RESOURCE).matches
    output = tmp_path / "output.epub"
    before = path_digest(publication)
    request = EditRequest(
        source=str(publication),
        output=str(output),
        source_sha256=before,
        operations=[
            operation(matches[0], "bird"),
            TextReplace.model_validate(
                {
                    **operation(matches[2], "dog").model_dump(),
                    "slot_sha256": {"operation_index": 0},
                }
            ),
        ],
    )
    with pytest.raises(EPUBError, match="same slot"):
        execute(request)
    assert not output.exists()
    assert path_digest(publication) == before


def test_compact_query_batch_reuses_multiple_documents(
    publication: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from epubkit.tools.content import document

    calls: list[str] = []
    original = document.read_document

    def read(package: Any, resource: str, parser: Any = None) -> Any:
        calls.append(resource)
        return original(package, resource, parser)

    monkeypatch.setattr(document, "read_document", read)
    second = "OPS/Text/two.xhtml"
    queries = [
        QueryOptions(resource=RESOURCE, text="猫"),
        QueryOptions(resource=second, text="猫"),
        QueryOptions(resource=RESOURCE, text="absent"),
    ]
    request = BatchQuery(
        operation="query.batch", source=str(publication), queries=queries
    )
    result = query_batch(request, compact=True)
    assert calls == [RESOURCE, second]
    assert result["source_sha256"] == path_digest(publication)
    rows = result["results"]
    assert isinstance(rows, list)
    assert all(set(row) == {"matches", "issues", "next_offset"} for row in rows)
    assert rows[2]["matches"] == []
    assert len(rows[0]["matches"]) == 4


def test_batch_inventory_reuses_rows_without_leaking_digests(
    publication: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    queries = [
        QueryOptions(kind="spine", limit=1),
        QueryOptions(kind="spine", offset=1, limit=1),
        QueryOptions(kind="spine", limit=1),
        QueryOptions(kind="resources", limit=1, include_digest=True),
        QueryOptions(kind="resources", limit=1),
        QueryOptions(kind="resources", resource=RESOURCE, include_digest=True),
    ]
    expected = [
        query_book(QueryRequest(source=str(publication), **query.model_dump()))
        for query in queries
    ]
    calls = {"spine": 0, "resources": 0}
    original_spine = Package.reading_order
    original_resources = Package.resources

    def spine(package: Package) -> Any:
        calls["spine"] += 1
        return original_spine(package)

    def resources(package: Package) -> Any:
        calls["resources"] += 1
        return original_resources(package)

    monkeypatch.setattr(Package, "reading_order", spine)
    monkeypatch.setattr(Package, "resources", resources)
    with ZipFile(publication) as archive:
        actual = query_many(
            Package(archive),
            queries,
            source=str(publication),
            sha256=path_digest(publication),
        )
    assert calls == {"spine": 1, "resources": 1}
    assert actual == expected
    actual[0].spine[0].properties.append("mutated")
    assert "mutated" not in actual[2].spine[0].properties
    actual[3].resources[0].properties.append("mutated")
    assert "mutated" not in actual[4].resources[0].properties
    assert actual[3].resources[0].sha256 is not None
    assert actual[4].resources[0].sha256 is None


def test_query_detects_source_replacement(
    publication: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("epubkit.engine.path_digest", lambda path: "0" * 64)
    with pytest.raises(EPUBError, match="Source changed during query") as error:
        query_book(QueryRequest(source=str(publication), include_digest=True))
    assert error.value.code == "STALE_SOURCE"
