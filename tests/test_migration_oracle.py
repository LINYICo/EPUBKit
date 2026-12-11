from pathlib import Path
from zipfile import ZipFile

import pytest

from benchmarks.migration_oracle import (
    equivalent_xhtml,
    verify_epub3_metadata,
    verify_migration,
)
from epubkit.book.archive import path_digest
from epubkit.book.package import etree
from epubkit.models import EditRequest
from epubkit.samples import sample_root
from epubkit.transaction import execute

LEGACY = (
    b'<?xml version="1.0"?>'
    b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
    b'"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
    b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">'
    b'<head><title>Title</title></head><body><p id="one">Text</p>'
    b'<table summary="Description"><tr><td>Cell</td></tr></table></body></html>'
)
MODERN = (
    b'<?xml version="1.0"?>'
    b"<!DOCTYPE html>"
    b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">'
    b'<head><title>Title</title></head><body><p id="one">Text</p>'
    b'<table aria-description="Description"><tr><td>Cell</td></tr></table>'
    b"</body></html>"
)


def test_allowed_legacy_normalization() -> None:
    assert equivalent_xhtml(LEGACY, MODERN)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"Text", b"Changed"),
        (b'id="one"', b'id="two"'),
        (b"Description", b"Other"),
        (b'lang="en"', b'lang="fr"'),
        (b"<p", b"<p class='new'"),
    ],
)
def test_reject_unauthorized_changes(old: bytes, new: bytes) -> None:
    assert not equivalent_xhtml(LEGACY, MODERN.replace(old, new))


def test_title_may_only_copy_registered_authored_label() -> None:
    empty = LEGACY.replace(b"<title>Title</title>", b"<title></title>")
    assert equivalent_xhtml(empty, MODERN, title="Title")
    assert not equivalent_xhtml(empty, MODERN)
    assert not equivalent_xhtml(empty, MODERN, title="Different")


def test_actual_kb_migration_oracle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = sample_root() / "epub2/kb-text-image.epub"
    output = tmp_path / "result.epub"
    execute(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=path_digest(source),
            operations=[],
        )
    )
    package = "OEBPS/content.opf"
    nav = "OEBPS/epubkit-nav.xhtml"
    with ZipFile(source) as archive:
        original = {
            info.filename: archive.read(info)
            for info in archive.infolist()
            if not info.is_dir()
        }
    with ZipFile(output) as archive:
        candidate = {
            info.filename: archive.read(info)
            for info in archive.infolist()
            if not info.is_dir()
        }

    def check(entries: dict[str, bytes]) -> None:
        with ZipFile(output, "w") as archive:
            for name, data in entries.items():
                archive.writestr(name, data)
        differences = {
            name
            for name in original.keys() | entries.keys()
            if original.get(name) != entries.get(name)
        }
        verify_migration(source, output, package, differences)

    check(candidate)
    with pytest.raises(AssertionError, match="unexpected missing or added"):
        check({**candidate, "unregistered.txt": b"extra"})
    for name, xpath in (
        (package, "//*[local-name()='meta'][@property='schema:dateModified']"),
        (package, "//*[local-name()='creator']"),
        (nav, "//*[local-name()='nav'][@*[local-name()='type']='landmarks']"),
    ):
        root = etree.fromstring(candidate[name])
        nodes = root.xpath(xpath)
        assert len(nodes) == 1
        nodes[0].getparent().remove(nodes[0])
        with pytest.raises(AssertionError):
            check({**candidate, name: etree.tostring(root)})
    root = etree.fromstring(candidate[package])
    manifest = root.find(".//{*}manifest")
    item = manifest[0]
    manifest.append(etree.fromstring(etree.tostring(item)))
    with pytest.raises(AssertionError, match="duplicate manifest ID"):
        check({**candidate, package: etree.tostring(root)})
    for property_name in ("svg", "cover-image"):
        root = etree.fromstring(candidate[package])
        node = root.xpath(f"//*[local-name()='item'][@properties='{property_name}']")[0]
        del node.attrib["properties"]
        with pytest.raises(AssertionError, match="incorrect manifest properties"):
            check({**candidate, package: etree.tostring(root)})


def test_epub3_package_changes_only_title_and_timestamp() -> None:
    source = sample_root() / "epub3/ocf-zip-valid.epub"
    with ZipFile(source) as archive:
        container = archive.read("META-INF/container.xml")
        name = etree.fromstring(container).find(".//{*}rootfile").get("full-path")
        before = archive.read(name)
    title = "Minimal EPUB 3.0"
    after = before.replace(title.encode(), (title + " (acceptance copy)").encode())
    verify_epub3_metadata(before, after, title)
    with pytest.raises(AssertionError, match="unauthorized EPUB 3 package change"):
        verify_epub3_metadata(before, after.replace(b">en</", b">fr</"), title)
