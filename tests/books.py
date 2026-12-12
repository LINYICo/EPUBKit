from pathlib import Path
from zipfile import ZipFile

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
    '<item id="chapter" href="{chapter}" media-type="application/xhtml+xml"/>'
    "{assets}</manifest>"
    '<spine><itemref idref="chapter"/></spine></package>'
)
NAV = (
    '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
    'xml:lang="en" lang="en"><head><title>Contents</title></head><body>'
    '<nav epub:type="toc"><h1>Contents</h1><ol><li><a href="{chapter}">Chapter</a></li>'
    "</ol></nav></body></html>"
)


def single_chapter(
    path: Path, chapter: str, markup: str, assets: str, files: dict[str, str | bytes]
) -> Path:
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip")
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OPS/book.opf", PACKAGE.format(chapter=chapter, assets=assets))
        archive.writestr("OPS/nav.xhtml", NAV.format(chapter=chapter))
        archive.writestr("OPS/" + chapter, markup)
        for name, data in files.items():
            archive.writestr(name, data)
    return path
