import hashlib
import random
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from epubkit.book import archive as storage
from epubkit.book.archive import (
    MIMETYPE,
    ArchiveView,
    check_archive,
    check_name,
    has_member,
    member_digest,
)
from epubkit.book.package import etree, parse_xml, xml_parser
from epubkit.book.paths import relative_href, resolve_resource
from epubkit.models import DeclarationEdit, EPUBError, TextLocation, TextReplace
from epubkit.tools.content.document import DocumentEdits, element_path, locate_element, slot_digest
from epubkit.tools.css.styles import StylesheetData

segment = st.text("abcXYZ019-_.~ %é中猫", min_size=1, max_size=12).filter(
    lambda s: s not in {".", ".."}
)
entry_paths = st.lists(segment, min_size=1, max_size=5).map("/".join)
bounded = settings(max_examples=150, deadline=None, derandomize=True)


@bounded
@given(entry_paths)
def test_benign_archive_names(path: str) -> None:
    assert check_name(path) is None
    assert check_name(path + "/") is None


@bounded
@given(entry_paths, entry_paths)
def test_benign_uri_round_trip(base: str, resource: str) -> None:
    base += ".xhtml"
    resource += ".css"
    href = relative_href(base, resource)
    assert " " not in href
    assert resolve_resource(base, href) == resource


@bounded
@given(
    st.lists(
        st.tuples(
            st.sampled_from(["overlay", "rename", "add", "delete"]),
            st.integers(0, 1000),
            st.binary(max_size=64),
        ),
        min_size=1,
        max_size=35,
    )
)
def test_archive_staging_model(ops: list[tuple[str, int, bytes]]) -> None:
    source = BytesIO()
    original = {
        "mimetype": MIMETYPE,
        "content/a.txt": b"a",
        "content/b.txt": b"b",
        "content/untouched.txt": b"untouched",
    }
    with ZipFile(source, "w", compression=ZIP_STORED) as target:
        for name, value in original.items():
            target.writestr(name, value)
    with ZipFile(source) as incoming:
        view = ArchiveView(incoming)
        model = dict(original)
        for i, (op, choice, data) in enumerate(ops):
            existing = sorted(n for n in model if n not in {"mimetype", "content/untouched.txt"})
            new = f"content/staged_{i}.txt"
            if op == "add" or not existing:
                view.apply({}, {}, {new: data}, set())
                model[new] = data
            else:
                name = existing[choice % len(existing)]
                if op == "overlay":
                    view.apply({name: data}, {}, {}, set())
                    model[name] = data
                elif op == "rename":
                    view.apply({}, {name: new}, {}, set())
                    model[new] = model.pop(name)
                else:
                    view.apply({}, {}, {}, {name})
                    del model[name]
            view.apply({}, {}, {}, set())
            assert set(view.namelist()) == set(model)
            assert has_member(view, "mimetype")
            assert not has_member(view, "content/absent.txt")
            for name, val in model.items():
                with view.open(name) as stream:
                    assert stream.read() == val
                    assert view.getinfo(name).file_size == len(val)
        with TemporaryDirectory() as temporary:
            output = Path(temporary) / "book.epub"
            view.write(output)
            with ZipFile(output) as resulting:
                check_archive(resulting)
                assert has_member(resulting, "mimetype")
                assert not has_member(resulting, "content/absent.txt")
                assert {name: resulting.read(name) for name in resulting.namelist()} == model
                for name, data in model.items():
                    expected = hashlib.sha256(data).hexdigest()
                    assert member_digest(view, name) == expected
                    assert member_digest(resulting, name) == expected
        assert {name: incoming.read(name) for name in incoming.namelist()} == original


@bounded
@given(st.lists(st.integers(1, 4), min_size=1, max_size=8), st.integers(0, 500))
def test_xhtml_element_positions(widths: list[int], seed: int) -> None:
    rng = random.Random(seed)
    root = etree.Element("{http://www.w3.org/1999/xhtml}html")
    parent = etree.SubElement(root, "{http://www.w3.org/1999/xhtml}body")
    parent_path = [1]
    expected = [(parent, parent_path)]
    for width in widths:
        children = []
        for position in range(1, width + 1):
            if rng.randrange(2):
                parent.append(etree.Comment("ordinary comment"))
            child = etree.SubElement(parent, "{http://www.w3.org/1999/xhtml}div")
            children.append(child)
            expected.append((child, [*parent_path, position]))
        selected = rng.randrange(width)
        parent = children[selected]
        parent_path = [*parent_path, selected + 1]
    tree = root.getroottree()
    for node, path in expected:
        assert element_path(node) == path
        assert locate_element(tree, path) is node


@pytest.mark.parametrize("path", [[0], [-1], [2], [1, 2], [2**100]])
def test_invalid_element_positions(path: list[int]) -> None:
    root = etree.fromstring(b"<root><child><leaf/></child><!-- comment --></root>")
    with pytest.raises(EPUBError) as failure:
        locate_element(root.getroottree(), path)
    assert failure.value.code == "STALE_TARGET"


@bounded
@given(
    st.lists(st.integers(1, 500), min_size=1, max_size=10),
    st.integers(501, 600),
    st.integers(0, 99),
)
def test_css_positional_update(values: list[int], new_value: int, index: int) -> None:
    index %= len(values)
    resource = "style/test.css"
    sheet_bytes = "".join(f".c{i}{{margin:{v}px;}}" for i, v in enumerate(values)).encode()
    sheet = StylesheetData(resource, sheet_bytes)
    row = list(sheet.inventory([]))[index]
    change = sheet.edit(
        DeclarationEdit(
            operation="style.declaration_replace",
            resource=resource,
            expected_sha256=row.expected_sha256,
            rule=row.rule_path[-1],
            index=row.index,
            css=f"margin:{new_value}px",
        )
    )
    assert change is not None
    expected = "".join(
        f".c{i}{{margin:{new_value if i == index else v}px;}}" for i, v in enumerate(values)
    ).encode()
    assert sheet.serialize() == expected
    reparsed = StylesheetData(resource, expected)
    assert list(reparsed.inventory([])) == list(sheet.inventory([]))
    assert reparsed.serialize() == expected


def test_reused_parser_preserves_security_settings() -> None:
    parser = xml_parser()
    with pytest.raises(EPUBError):
        parse_xml(b"<broken", parser=parser)
    assert parse_xml(b"<root>Text</root>", parser=parser).getroot().text == "Text"
    with pytest.raises(EPUBError, match="DTD"):
        parse_xml(
            b'<!DOCTYPE root [<!ENTITY example "ordinary">]><root>&example;</root>', parser=parser
        )
    assert parse_xml(b"<root>Again</root>", parser=parser).getroot().text == "Again"


@bounded
@given(st.lists(st.text("abc猫é", min_size=1, max_size=12), min_size=1, max_size=10))
def test_staged_text_digest_matches_literal(values: list[str]) -> None:
    resource = "chapter.xhtml"
    raw = (
        b'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Book</title>'
        b"</head><body><p>seed</p></body></html>"
    )
    location = TextLocation(resource=resource, path=[2, 1], slot="text")
    literal = DocumentEdits({resource}, lambda _: raw)
    staged = DocumentEdits({resource}, lambda _: raw)
    digests: dict[int, tuple[TextLocation, str]] = {}
    current = "seed"
    for index, value in enumerate(values):
        operation = TextReplace(
            operation="content.replace_text",
            target=location,
            slot_sha256=slot_digest(current),
            offset=0,
            expected=current,
            value=value,
        )
        binding = (
            operation
            if index == 0
            else TextReplace.model_validate(
                {**operation.model_dump(), "slot_sha256": {"operation_index": index - 1}}
            )
        )
        assert literal.replace(operation) == staged.replace(binding, digests, index)
        current = value
    expected: dict[str, bytes] = {}
    actual: dict[str, bytes] = {}
    expected.update(literal.drain())
    actual.update(staged.drain())
    assert actual == expected
    root = etree.fromstring(actual.get(resource, raw))
    assert root.findtext(".//{http://www.w3.org/1999/xhtml}p") == values[-1]
    assert root.findtext(".//{http://www.w3.org/1999/xhtml}title") == "Book"
    assert digests[len(values) - 1] == (location, slot_digest(values[-1]))


def test_staged_byte_limit_follows_replacements_and_renames(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(storage, "MAX_STAGED_BYTES", 6)
    view = ArchiveView(None)
    view.apply({}, {}, {"a": b"1234", "b": b"56"}, set())
    view.apply({"a": b"1"}, {"a": "c"}, {"d": b"23456"}, {"b"})
    assert storage.read_xml(view, "c") == b"1"
    with pytest.raises(EPUBError) as failure:
        view.apply({"c": b"12"}, {}, {}, set())
    assert failure.value.code == "RESOURCE_LIMIT"


def test_large_staged_members_stream_to_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = random.Random(11).randbytes(2 * 1024**2 + 3)
    path = tmp_path / "candidate.epub"
    view = ArchiveView(None)
    view.apply({}, {}, {"large.bin": data}, set())
    original = ZipFile.writestr

    def bounded_write(self, name, value, **kwargs):
        assert len(value) <= 1024**2
        return original(self, name, value, **kwargs)

    monkeypatch.setattr(ZipFile, "writestr", bounded_write)
    view.write(path)
    with ZipFile(path) as archive:
        check_archive(archive)
        assert archive.read("large.bin") == data
