from typing import Any

from epubkit import models
from epubkit.book import package
from epubkit.book.package import etree
from epubkit.jsonio import load_json
from epubkit.models import EPUBError
from epubkit.models.base import name_set, reject_if
from epubkit.tools.content.document import XHTML, parse_document

EPUB_NS = "http://www.idpf.org/2007/ops"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
HTML_TAGS = name_set(
    "html head title meta link style body div span p br hr h1 h2 h3 h4 h5 h6 a img ul "
    "ol li dl dt dd em strong b i u s small sub sup blockquote pre code table caption "
    "thead tbody tfoot tr th td col colgroup section article header footer main aside "
    "figure figcaption"
)
HTML_ATTRIBUTES = name_set(
    "id class style title lang dir href src alt width height rel type media charset "
    "name content colspan rowspan scope start reversed value cite headers role hidden "
    "span"
)


def element(parent: Any, tag: str, text: str | None = None, **attributes: str) -> Any:
    node = etree.SubElement(parent, tag, attrib=attributes)
    node.text = text
    return node


def document(title: str, language: str, *, nav: bool = False) -> tuple[Any, Any]:
    ns = {None: XHTML[1:-1]}
    if nav:
        ns["epub"] = EPUB_NS
    root = etree.Element(XHTML + "html", nsmap=ns, attrib={XML_LANG: language, "lang": language})
    head = element(root, XHTML + "head")
    element(head, XHTML + "title", title)
    return root, element(root, XHTML + "body")


def import_html(data: bytes, title: str, language: str) -> bytes:
    try:
        text = data.decode("utf-8-sig")
        parser = etree.HTMLParser(
            encoding="UTF-8", no_network=True, recover=False, huge_tree=False, remove_comments=False
        )
        tree = etree.fromstring(text.encode("utf-8"), parser)
    except (UnicodeError, etree.XMLSyntaxError) as exc:
        raise EPUBError("INVALID_HTML", "HTML must be parseable UTF-8") from exc
    if tree is None or tree.tag != "html":
        raise EPUBError("INVALID_HTML", "Expected an HTML document")
    if tree.xpath("//processing-instruction()"):
        raise EPUBError("UNSUPPORTED_HTML", "Processing instructions are unsupported")
    for node in tree.iter():
        if isinstance(node, etree._Comment):
            continue
        if not isinstance(node.tag, str) or node.tag not in HTML_TAGS:
            raise EPUBError("UNSUPPORTED_HTML", "Unsupported HTML element")
        if any(
            key not in HTML_ATTRIBUTES and not key.startswith(("data-", "aria-"))
            for key in node.attrib
        ):
            raise EPUBError("UNSUPPORTED_HTML", "Unsupported HTML attribute")
        node.tag = XHTML + node.tag
    root = etree.Element(XHTML + "html", nsmap={None: XHTML[1:-1]}, attrib=dict(tree.attrib))
    root.text = tree.text
    root.extend(list(tree))
    root.set("lang", root.get("lang") or language)
    root.set(XML_LANG, root.get("lang"))
    heads = root.findall(XHTML + "head")
    if not heads:
        head = etree.Element(XHTML + "head")
        root.insert(0, head)
    elif len(heads) == 1:
        head = heads[0]
    else:
        raise EPUBError("INVALID_HTML", "Expected at most one head")
    titles = head.findall(XHTML + "title")
    if not titles:
        element(head, XHTML + "title", title)
    elif len(titles) != 1:
        raise EPUBError("INVALID_HTML", "Expected one document title")
    reject_if(len(root.findall(XHTML + "body")) != 1, "INVALID_HTML", "Expected one body")
    return package.xml_bytes(root)


def import_chapter(
    chapter: models.CreateChapter | models.ChapterAdd,
    data: bytes,
    language: str,
    *,
    normalize: bool = False,
) -> bytes:
    viewport = chapter.viewport if isinstance(chapter, models.CreateChapter) else None
    if chapter.format == "xhtml":
        tree = parse_document(data)
        if tree.docinfo.doctype and (tree.docinfo.public_id or tree.docinfo.system_url):
            raise EPUBError(
                "UNSUPPORTED_XML", "EPUB 3 creation does not import legacy external DTDs"
            )
        if tree.xpath("boolean(//processing-instruction())"):
            raise EPUBError("UNSUPPORTED_XML", "Processing instructions are unsupported")
    else:
        data = render_chapter(chapter, data, language)
        if not normalize and viewport is None:
            return data
        tree = parse_document(data)
    if viewport is not None and add_viewport(tree.getroot(), viewport):
        return package.xml_bytes(tree)
    return package.xml_bytes(tree) if normalize else data


def render_chapter(
    chapter: models.CreateChapter | models.ChapterAdd, data: bytes, language: str
) -> bytes:
    if chapter.format == "html":
        return import_html(data, chapter.title, language)
    root, body = document(chapter.title, language)
    if chapter.format == "json":
        try:
            content = models.ChapterJSON.model_validate(load_json(data.decode("utf-8")))
        except ValueError as exc:
            raise EPUBError("INVALID_JSON_CONTENT", "Expected explicit text blocks") from exc
        for block in content.blocks:
            element(body, XHTML + block.tag, block.text)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError as exc:
            raise EPUBError("INVALID_TEXT", "Text input must be UTF-8") from exc
        element(body, XHTML + "h1", chapter.title)
        for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            element(body, XHTML + "p", line)
    return package.xml_bytes(root)


def add_viewport(root: Any, viewport: models.Viewport) -> bool:
    heads = root.findall(XHTML + "head")
    reject_if(len(heads) != 1, "INVALID_XHTML", "Fixed-layout XHTML requires one head")
    head = heads[0]
    existing = [
        node
        for node in head.findall(XHTML + "meta")
        if node.get("name", "").strip().lower() == "viewport"
    ]
    width, height = str(viewport.width), str(viewport.height)
    content = f"width={width}, height={height}"
    if existing:
        parts = [
            tuple(part.strip() for part in item.split("=", 1))
            for item in existing[0].get("content", "").split(",")
        ]
        if len(existing) != 1 or sorted(parts) != [("height", height), ("width", width)]:
            raise EPUBError(
                "INVALID_VIEWPORT", "Existing viewport differs from explicit dimensions"
            )
        return False
    element(head, XHTML + "meta", name="viewport", content=content)
    return True
