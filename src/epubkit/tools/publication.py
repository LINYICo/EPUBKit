from datetime import UTC, datetime
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4
from zipfile import ZipFile

from epubkit.book.archive import (
    MAX_XML_BYTES,
    check_archive,
    path_digest,
    read_input,
    write_candidate,
)
from epubkit.book.package import DC, OCF, OPF, Package, etree, parse_xml
from epubkit.models import (
    Change,
    CreateChapter,
    CreateRequest,
    EditResult,
    EPUBError,
)
from epubkit.tools.content import XHTML
from epubkit.tools.images import MAX_IMAGE_BYTES, verify_image
from epubkit.transaction import output_path, validate_and_publish

EPUB_NS = "http://www.idpf.org/2007/ops"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
PACKAGE_PATH = "EPUB/book.opf"
MAX_IMPORT_BYTES = 128 * 1024**2
IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
HTML_TAGS = {
    "html",
    "head",
    "title",
    "meta",
    "link",
    "style",
    "body",
    "div",
    "span",
    "p",
    "br",
    "hr",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "a",
    "img",
    "ul",
    "ol",
    "li",
    "dl",
    "dt",
    "dd",
    "em",
    "strong",
    "b",
    "i",
    "u",
    "s",
    "small",
    "sub",
    "sup",
    "blockquote",
    "pre",
    "code",
    "table",
    "caption",
    "thead",
    "tbody",
    "tfoot",
    "tr",
    "th",
    "td",
    "col",
    "colgroup",
    "section",
    "article",
    "header",
    "footer",
    "main",
    "aside",
    "figure",
    "figcaption",
}
HTML_ATTRIBUTES = {
    "id",
    "class",
    "style",
    "title",
    "lang",
    "dir",
    "href",
    "src",
    "alt",
    "width",
    "height",
    "rel",
    "type",
    "media",
    "charset",
    "name",
    "content",
    "colspan",
    "rowspan",
    "scope",
    "start",
    "reversed",
    "value",
    "cite",
    "headers",
    "role",
    "hidden",
    "span",
}


def element(parent: Any, tag: str, text: str | None = None, **attributes: str) -> Any:
    node = etree.SubElement(parent, tag, attrib=attributes)
    node.text = text
    return node


def xml_bytes(root: Any) -> bytes:
    data = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    if len(data) > MAX_XML_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Generated XML exceeds byte limit")
    return data


def document(title: str, language: str, *, nav: bool = False) -> tuple[Any, Any]:
    ns = {None: XHTML[1:-1]}
    if nav:
        ns["epub"] = EPUB_NS
    root = etree.Element(
        XHTML + "html", nsmap=ns, attrib={XML_LANG: language, "lang": language}
    )
    head = element(root, XHTML + "head")
    element(head, XHTML + "title", title)
    return root, element(root, XHTML + "body")


def import_html(data: bytes, title: str, language: str) -> bytes:
    try:
        text = data.decode("utf-8-sig")
        parser = etree.HTMLParser(
            encoding="UTF-8",
            no_network=True,
            recover=False,
            huge_tree=False,
            remove_comments=False,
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
    root = etree.Element(
        XHTML + "html", nsmap={None: XHTML[1:-1]}, attrib=dict(tree.attrib)
    )
    root.text = tree.text
    for child in list(tree):
        root.append(child)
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
    if len(root.findall(XHTML + "body")) != 1:
        raise EPUBError("INVALID_HTML", "Expected one body")
    return xml_bytes(root)


def import_chapter(chapter: CreateChapter, data: bytes, language: str) -> bytes:
    if chapter.format == "txt":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError as exc:
            raise EPUBError("INVALID_TEXT", "Text input must be UTF-8") from exc
        root, body = document(chapter.title, language)
        element(body, XHTML + "h1", chapter.title)
        for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            element(body, XHTML + "p", line)
        return xml_bytes(root)
    if chapter.format == "html":
        return import_html(data, chapter.title, language)
    tree = parse_xml(data, xhtml=True)
    root = tree.getroot()
    if root.tag != XHTML + "html" or len(root.findall(XHTML + "body")) != 1:
        raise EPUBError("INVALID_XHTML", "Expected XHTML html and one body")
    if tree.docinfo.doctype and (tree.docinfo.public_id or tree.docinfo.system_url):
        raise EPUBError(
            "UNSUPPORTED_XML", "EPUB 3 creation does not import legacy external DTDs"
        )
    if tree.xpath("//processing-instruction()"):
        raise EPUBError("UNSUPPORTED_XML", "Processing instructions are unsupported")
    return data


def build_publication(
    request: CreateRequest, candidate: Path
) -> list[tuple[Path, str]]:
    if not request.title.strip() or not request.language.strip():
        raise EPUBError("INVALID_METADATA", "Title and language must not be blank")
    if request.identifier is not None and not request.identifier.strip():
        raise EPUBError("INVALID_METADATA", "Identifier must not be blank")
    if any(not creator.strip() for creator in request.creators):
        raise EPUBError("INVALID_METADATA", "Creator must not be blank")
    container = etree.Element(OCF + "container", nsmap={None: OCF[1:-1]}, version="1.0")
    roots = element(container, OCF + "rootfiles")
    element(
        roots,
        OCF + "rootfile",
        **{
            "full-path": PACKAGE_PATH,
            "media-type": "application/oebps-package+xml",
        },
    )
    root = etree.Element(
        OPF + "package",
        nsmap={None: OPF[1:-1], "dc": DC[1:-1]},
        attrib={
            "version": "3.0",
            "unique-identifier": "uid",
            XML_LANG: request.language,
        },
    )
    metadata = element(root, OPF + "metadata")
    element(
        metadata,
        DC + "identifier",
        request.identifier or f"urn:uuid:{uuid4()}",
        id="uid",
    )
    element(metadata, DC + "title", request.title)
    element(metadata, DC + "language", request.language)
    for creator in request.creators:
        element(metadata, DC + "creator", creator)
    element(
        metadata,
        OPF + "meta",
        datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        property="dcterms:modified",
    )
    manifest = element(root, OPF + "manifest")
    element(
        manifest,
        OPF + "item",
        id="nav",
        href="nav.xhtml",
        properties="nav",
        **{"media-type": "application/xhtml+xml"},
    )
    spine = element(root, OPF + "spine")
    nav_root, nav_body = document(request.title, request.language, nav=True)
    nav = element(nav_body, XHTML + "nav", **{f"{{{EPUB_NS}}}type": "toc"})
    element(nav, XHTML + "h1", request.title)
    ordered = element(nav, XHTML + "ol")
    resources: dict[str, bytes] = {}
    inputs: list[tuple[Path, str]] = []
    filenames: set[str] = set()
    total = 0
    image_names: dict[str, str] = {}
    for image in request.images:
        if image.filename.casefold() in image_names:
            raise EPUBError("OUTPUT_CONFLICT", "Duplicate image filename")
        image_names[image.filename.casefold()] = image.filename
        source, data = read_input(image.source, image.sha256, MAX_IMAGE_BYTES, "Image")
        media = IMAGE_TYPES[Path(image.filename).suffix]
        verify_image(data, media)
        total += len(data)
        if total > MAX_IMPORT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Publication import exceeds byte limit")
        inputs.append((source, image.sha256))
        href = "images/" + image.filename
        properties = (
            {"properties": "cover-image"}
            if request.cover is not None and request.cover.filename == image.filename
            else {}
        )
        element(
            manifest,
            OPF + "item",
            id=f"image-{len(image_names)}",
            href=href,
            **{"media-type": media, **properties},
        )
        resources["EPUB/" + href] = data
    if request.stylesheets:
        css: Any = import_module("tinycss2")
        stylesheet_names: set[str] = set()
        for index, stylesheet in enumerate(request.stylesheets, 1):
            if stylesheet.filename.casefold() in stylesheet_names:
                raise EPUBError("OUTPUT_CONFLICT", "Duplicate stylesheet filename")
            stylesheet_names.add(stylesheet.filename.casefold())
            source, data = read_input(
                stylesheet.source, stylesheet.sha256, MAX_XML_BYTES, "Stylesheet"
            )
            try:
                data.decode("utf-8-sig")
            except UnicodeError as exc:
                raise EPUBError("INVALID_CSS", "Stylesheet must be UTF-8") from exc
            rules, encoding = css.parse_stylesheet_bytes(data)
            if encoding.name != "utf-8" or any(rule.type == "error" for rule in rules):
                raise EPUBError("INVALID_CSS", "Stylesheet must be valid UTF-8 CSS")
            total += len(data)
            if total > MAX_IMPORT_BYTES:
                raise EPUBError(
                    "RESOURCE_LIMIT", "Publication import exceeds byte limit"
                )
            inputs.append((source, stylesheet.sha256))
            href = "styles/" + stylesheet.filename
            element(
                manifest,
                OPF + "item",
                id=f"stylesheet-{index}",
                href=href,
                **{"media-type": "text/css"},
            )
            resources["EPUB/" + href] = data
    if request.cover is not None:
        cover = request.cover
        if image_names.get(cover.filename.casefold()) != cover.filename:
            raise EPUBError(
                "INVALID_COVER", "Cover must name an imported image exactly"
            )
        if not cover.title.strip():
            raise EPUBError("INVALID_METADATA", "Cover title must not be blank")
        cover_root, cover_body = document(cover.title, request.language)
        element(
            cover_body, XHTML + "img", src="images/" + cover.filename, alt=cover.alt
        )
        resources["EPUB/cover.xhtml"] = xml_bytes(cover_root)
        element(
            manifest,
            OPF + "item",
            id="cover-page",
            href="cover.xhtml",
            **{"media-type": "application/xhtml+xml"},
        )
        element(spine, OPF + "itemref", idref="cover-page")
        item = element(ordered, XHTML + "li")
        element(item, XHTML + "a", cover.title, href="cover.xhtml")
    for index, chapter in enumerate(request.chapters, 1):
        if not chapter.title.strip():
            raise EPUBError("INVALID_METADATA", "Chapter title must not be blank")
        filename = chapter.filename or f"chapter-{index:04d}.xhtml"
        if filename.casefold() in filenames:
            raise EPUBError("OUTPUT_CONFLICT", "Duplicate chapter filename")
        filenames.add(filename.casefold())
        source, data = read_input(
            chapter.source, chapter.sha256, MAX_XML_BYTES, "Chapter"
        )
        imported = import_chapter(chapter, data, request.language)
        total += len(data) + len(imported)
        if total > MAX_IMPORT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Publication import exceeds byte limit")
        inputs.append((source, chapter.sha256))
        href = f"text/{filename}"
        identifier = f"chapter-{index}"
        resources[f"EPUB/{href}"] = imported
        element(
            manifest,
            OPF + "item",
            id=identifier,
            href=href,
            **{"media-type": "application/xhtml+xml"},
        )
        element(spine, OPF + "itemref", idref=identifier)
        item = element(ordered, XHTML + "li")
        element(item, XHTML + "a", chapter.title, href=href)
    resources["META-INF/container.xml"] = xml_bytes(container)
    resources[PACKAGE_PATH] = xml_bytes(root)
    resources["EPUB/nav.xhtml"] = xml_bytes(nav_root)
    write_candidate(None, candidate, {}, additions=resources)
    return inputs


def create(request: CreateRequest, *, prepare: bool = False) -> EditResult:
    from epubkit.tools.resources import ReferenceScan

    output = output_path(request.output)
    with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
        candidate = Path(temporary) / "candidate.epub"
        inputs = build_publication(request, candidate)
        with ZipFile(candidate) as archive:
            check_archive(archive)
            scan = ReferenceScan(Package(archive), reject_external=True)
            scan.run()
            if scan.issues:
                raise EPUBError(
                    "INCOMPLETE_REFERENCES",
                    "Imported content contains unresolved references",
                    {"issues": scan.issues},
                )

        def verify_inputs() -> None:
            for source, expected in dict.fromkeys(inputs):
                if path_digest(source) != expected:
                    raise EPUBError(
                        "STALE_SOURCE", "Input source changed during creation"
                    )

        result = EditResult(
            path=str(output),
            changed=True,
            version="3.0",
            validated=False,
            changes=[
                Change(field="publication.create", before=None, after=request.title)
            ],
        )
        if prepare:
            from epubkit.preview import store_preview

            verify_inputs()
            return store_preview(candidate, result, request, inputs)
        result.validation = validate_and_publish(candidate, output, verify_inputs)
        result.validated = True
        result.published = True
        result.output_sha256 = str(result.validation["output_sha256"])
        return result
