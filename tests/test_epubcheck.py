from pathlib import Path
from shutil import which
from zipfile import ZIP_STORED, ZipFile

import pytest
from PIL import Image

from epubkit.book.archive import path_digest
from epubkit.engine import inspect_book, query_book
from epubkit.models import (
    CoverReplace,
    EditRequest,
    EditResult,
    EPUBError,
    MetadataAdd,
    MetadataRemove,
    MetadataReplace,
    NavigationRename,
    QueryRequest,
    TextReplace,
)
from epubkit.transaction import execute
from epubkit.validation import validate


def execute_checked(request: EditRequest) -> EditResult:
    try:
        return execute(request)
    except EPUBError as exc:
        pytest.fail(f"{exc}: {exc.details}")


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_epub3_edit_with_real_validator(tmp_path: Path) -> None:
    source = tmp_path / "source.epub"
    output = tmp_path / "output.epub"
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="book.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    package = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/"
 version="3.0" unique-identifier="uid" xml:lang="en">
<metadata><dc:identifier id="uid">urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13</dc:identifier>
<dc:title>Old</dc:title><dc:language>en</dc:language><dc:subject>Old subject</dc:subject>
<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata>
<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>
<item id="cover" href="cover.png" media-type="image/png" properties="cover-image"/></manifest>
<spine><itemref idref="chapter"/></spine></package>"""
    nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"
 xml:lang="en" lang="en"><head><title>Contents</title></head><body>
<nav epub:type="toc"><h1>Contents</h1><ol><li><a href="chapter.xhtml">Chapter</a></li></ol></nav>
</body></html>"""
    chapter = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">
<head><title>Chapter</title></head><body><h1>Chapter</h1><p>Unchanged text.</p></body></html>"""
    original_cover = tmp_path / "old.png"
    replacement_cover = tmp_path / "new.png"
    with Image.new("RGB", (100, 150), "red") as image:
        image.save(original_cover)
    with Image.new("RGB", (100, 150), "blue") as image:
        image.save(replacement_cover)
    with ZipFile(source, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("book.opf", package)
        archive.writestr("nav.xhtml", nav)
        archive.writestr("chapter.xhtml", chapter)
        archive.write(original_cover, "cover.png")
    accepted, report = validate(source)
    assert accepted, report
    before = path_digest(source)
    query = query_book(
        QueryRequest(source=str(source), resource="chapter.xhtml", text="Unchanged")
    )
    match = query.matches[0]
    entry = query_book(QueryRequest(source=str(source), kind="navigation")).navigation[
        0
    ]
    result = execute_checked(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=before,
            operations=[
                MetadataReplace(field="title", expected="Old", value="New"),
                NavigationRename(
                    operation="navigation.rename",
                    resource=entry.resource,
                    path=entry.path,
                    expected_href=entry.href,
                    expected=entry.label,
                    value="New chapter",
                ),
                TextReplace(
                    operation="content.replace_text",
                    target=match.target,
                    slot_sha256=match.slot_sha256,
                    offset=match.offset,
                    expected=match.expected,
                    value="Edited",
                ),
                MetadataAdd(
                    operation="metadata.add",
                    field="publisher",
                    expected_count=0,
                    value="Publisher",
                ),
                MetadataRemove(
                    operation="metadata.remove", field="subject", expected="Old subject"
                ),
                CoverReplace(
                    operation="cover.replace",
                    resource="cover.png",
                    expected_sha256=path_digest(original_cover),
                    image=str(replacement_cover),
                    image_sha256=path_digest(replacement_cover),
                ),
            ],
        )
    )
    assert result.validated
    assert path_digest(source) == before
    assert inspect_book(output).metadata["title"] == ["New"]
    assert inspect_book(output).metadata["publisher"] == ["Publisher"]
    assert "subject" not in inspect_book(output).metadata
    with ZipFile(output) as archive:
        assert b"Edited text." in archive.read("chapter.xhtml")
        assert b"New chapter" in archive.read("nav.xhtml")
        assert archive.read("cover.png") == replacement_cover.read_bytes()


@pytest.mark.skipif(which("epubcheck") is None, reason="EPUBCheck unavailable")
def test_epub2_cover_with_real_validator(tmp_path: Path) -> None:
    source = tmp_path / "source.epub"
    output = tmp_path / "output.epub"
    original_cover = tmp_path / "original.png"
    replacement_cover = tmp_path / "replacement.png"
    for path, color in [(original_cover, "red"), (replacement_cover, "blue")]:
        with Image.new("RGB", (100, 150), color) as image:
            image.save(path)
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OPS/book.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>"""
    package = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/"
 version="2.0" unique-identifier="uid">
<metadata><dc:identifier id="uid">urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13</dc:identifier>
<dc:title>Original</dc:title><dc:language>en</dc:language>
<meta name="cover" content="cover"/></metadata>
<manifest><item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>
<item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/>
<item id="cover" href="cover.png" media-type="image/png"/></manifest>
<spine toc="ncx"><itemref idref="chapter"/></spine></package>"""
    ncx = """<?xml version="1.0" encoding="UTF-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1" xml:lang="en">
<head><meta name="dtb:uid" content="urn:uuid:53c87610-2edb-4f2f-8800-693b3f040e13"/>
<meta name="dtb:depth" content="1"/>
<meta name="dtb:totalPageCount" content="0"/>
<meta name="dtb:maxPageNumber" content="0"/></head>
<docTitle><text>Original</text></docTitle><navMap>
<navPoint id="chapter" playOrder="1"><navLabel><text>Chapter</text></navLabel>
<content src="chapter.xhtml"/></navPoint></navMap></ncx>"""
    chapter = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">
<head><title>Chapter</title></head><body><h1>Chapter</h1>
<p><img src="cover.png" alt="Cover" /></p></body></html>"""
    with ZipFile(source, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("OPS/book.opf", package)
        archive.writestr("OPS/toc.ncx", ncx)
        archive.writestr("OPS/chapter.xhtml", chapter)
        archive.write(original_cover, "OPS/cover.png")
    accepted, report = validate(source)
    assert accepted, report
    assert (
        len(query_book(QueryRequest(source=str(source), text="Chapter")).matches) == 1
    )
    before = path_digest(source)
    entry = query_book(QueryRequest(source=str(source), kind="navigation")).navigation[
        0
    ]
    result = execute_checked(
        EditRequest(
            source=str(source),
            output=str(output),
            source_sha256=before,
            operations=[
                NavigationRename(
                    operation="navigation.rename",
                    resource=entry.resource,
                    path=entry.path,
                    expected_href=entry.href,
                    expected=entry.label,
                    value="New chapter",
                ),
                CoverReplace(
                    operation="cover.replace",
                    resource="OPS/cover.png",
                    expected_sha256=path_digest(original_cover),
                    image=str(replacement_cover),
                    image_sha256=path_digest(replacement_cover),
                ),
            ],
        )
    )
    assert result.validated
    assert path_digest(source) == before
    with ZipFile(output) as archive:
        assert b'version="3.0"' in archive.read("OPS/book.opf")
        assert b"New chapter" in archive.read("OPS/epubkit-nav.xhtml")
        assert b"cover-image" in archive.read("OPS/book.opf")
        assert b"New chapter" in archive.read("OPS/toc.ncx")
        upgraded_chapter = archive.read("OPS/chapter.xhtml")
        assert b"<!DOCTYPE html>" in upgraded_chapter
        assert b"DTD XHTML" not in upgraded_chapter
        assert b'lang="en"' in upgraded_chapter
        assert b'src="cover.png"' in upgraded_chapter
        assert b"<h1>Chapter</h1>" in upgraded_chapter
        assert archive.read("OPS/cover.png") == replacement_cover.read_bytes()
