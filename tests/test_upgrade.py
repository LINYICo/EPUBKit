from pathlib import Path
from shutil import which
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from epubkit.book.archive import MIMETYPE, check_archive, path_digest
from epubkit.engine import inspect_book, query_book
from epubkit.models import EditRequest, EPUBError, QueryRequest
from epubkit.transaction import execute

CONTAINER = b'<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
OPF = b'<package xmlns="http://www.idpf.org/2007/opf" xmlns:opf="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/" version="2.0" unique-identifier="uid"><metadata><dc:identifier id="uid">urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13</dc:identifier><dc:title>Book</dc:title><dc:language>en</dc:language><dc:creator opf:role="aut" opf:file-as="Author, A">A Author</dc:creator></metadata><manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine toc="ncx"><itemref idref="chapter"/></spine></package>'
NCX = b'<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="en"><head><meta name="dtb:uid" content="urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13"/><meta name="dtb:depth" content="2"/><meta name="dtb:totalPageCount" content="0"/><meta name="dtb:maxPageNumber" content="0"/></head><docTitle><text>Book</text></docTitle><navMap><navPoint id="chapter" playOrder="1"><navLabel><text>Chapter</text></navLabel><content src="chapter.xhtml"/><navPoint id="section" playOrder="2"><navLabel><text>Section</text></navLabel><content src="chapter.xhtml#section"/></navPoint></navPoint></navMap></ncx>'
XHTML = b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en"><head><title>Chapter</title></head><body><h1>Chapter</h1><p id="section">Text</p></body></html>'


def legacy(
    path: Path, *, bad_mime: bool = False, opf: bytes = OPF, ncx: bytes = NCX
) -> None:
    with ZipFile(path, "w") as archive:
        if bad_mime:
            archive.writestr("META-INF/container.xml", CONTAINER)
            archive.writestr("mimetype", MIMETYPE, compress_type=ZIP_DEFLATED)
        else:
            archive.writestr("mimetype", MIMETYPE, compress_type=ZIP_STORED)
            archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", opf)
        archive.writestr("OPS/toc.ncx", ncx)
        archive.writestr("OPS/chapter.xhtml", XHTML)


def upgrade_request(source: Path, output: Path) -> EditRequest:
    return EditRequest(
        source=str(source),
        output=str(output),
        source_sha256=path_digest(source),
        operations=[],
    )


def assert_upgrade(tmp_path: Path, bad_mime: bool = False) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, bad_mime=bad_mime)
    original = path_digest(source)
    if bad_mime:
        with pytest.raises(EPUBError, match="mimetype"):
            inspect_book(source)
        assert inspect_book(source, repairable=True).container_issue is not None
    result = execute(upgrade_request(source, output))
    assert (
        result.validated
        and result.version == "3.0"
        and result.target_standard == "EPUB 3.3"
    )
    assert result.published and path_digest(source) == original
    assert any(change.field == "publication.upgrade" for change in result.changes)
    with ZipFile(output) as archive:
        check_archive(archive)
        assert archive.read("OPS/chapter.xhtml") == XHTML
        assert archive.read("OPS/toc.ncx") == NCX
        assert b'property="role"' in archive.read("OPS/book.opf")
        assert b'property="file-as"' in archive.read("OPS/book.opf")
        assert b"chapter.xhtml#section" in archive.read("OPS/epubkit-nav.xhtml")
    entries = query_book(QueryRequest(source=str(output), kind="navigation")).navigation
    assert [
        (entry.label, entry.depth) for entry in entries if entry.format == "nav"
    ] == [("Chapter", 0), ("Section", 1)]


@pytest.mark.parametrize("bad_mime", [False, True])
def test_upgrade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_mime: bool
) -> None:
    monkeypatch.setattr(
        "epubkit.transaction.validate", lambda path: (True, {"messages": []})
    )
    assert_upgrade(tmp_path, bad_mime)


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_upgrade_with_real_epubcheck(tmp_path: Path) -> None:
    assert_upgrade(tmp_path, True)


def test_missing_identifier(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, opf=OPF.replace(b'unique-identifier="uid"', b""))
    with pytest.raises(EPUBError, match="unique identifier"):
        execute(upgrade_request(source, output))
    assert not output.exists()


def test_upgrade_requires_strict_validation(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source)
    request = upgrade_request(source, output)
    request.allow_existing_errors = True
    with pytest.raises(EPUBError, match="strict EPUB 3.3"):
        execute(request)
    assert not output.exists()


def test_disable_container_repair(tmp_path: Path) -> None:
    source, output = tmp_path / "legacy.epub", tmp_path / "modern.epub"
    legacy(source, bad_mime=True)
    request = upgrade_request(source, output)
    request.repair_mimetype = False
    with pytest.raises(EPUBError, match="mimetype"):
        execute(request)
    assert not output.exists()
