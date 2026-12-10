from collections.abc import Callable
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
    read_input,
    verify_input_digests,
    write_candidate,
)
from epubkit.book.package import DC, OCF, OPF, Package, etree, parse_xml, xml_bytes
from epubkit.models import (
    Change,
    ChapterJSON,
    Contract,
    CreateChapter,
    CreateRequest,
    EditResult,
    EPUBError,
    Viewport,
)
from epubkit.publication.atomic import mark_published, output_path, validate_and_publish
from epubkit.tools.content.document import XHTML, parse_document
from epubkit.tools.resources.images import MAX_IMAGE_BYTES, verify_image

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
    if chapter.format == "json":
        from pydantic import ValidationError

        try:
            content = ChapterJSON.model_validate_json(data)
        except ValidationError as exc:
            raise EPUBError(
                "INVALID_JSON_CONTENT", "Expected explicit text blocks"
            ) from exc
        root, body = document(chapter.title, language)
        for block in content.blocks:
            element(body, XHTML + block.tag, block.text)
        return xml_bytes(root)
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
    tree = parse_document(data)
    if tree.docinfo.doctype and (tree.docinfo.public_id or tree.docinfo.system_url):
        raise EPUBError(
            "UNSUPPORTED_XML", "EPUB 3 creation does not import legacy external DTDs"
        )
    if tree.xpath("//processing-instruction()"):
        raise EPUBError("UNSUPPORTED_XML", "Processing instructions are unsupported")
    return data


def add_viewport(data: bytes, viewport: Viewport) -> bytes:
    tree = parse_xml(data, xhtml=True)
    heads = tree.getroot().findall(XHTML + "head")
    if len(heads) != 1:
        raise EPUBError("INVALID_XHTML", "Fixed-layout XHTML requires one head")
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
        if len(existing) != 1 or sorted(parts) != [
            ("height", height),
            ("width", width),
        ]:
            raise EPUBError(
                "INVALID_VIEWPORT", "Existing viewport differs from explicit dimensions"
            )
        return data
    element(head, XHTML + "meta", name="viewport", content=content)
    return xml_bytes(tree)


def validate_stylesheet(data: bytes) -> None:
    css: Any = import_module("tinycss2")
    try:
        data.decode("utf-8-sig")
    except UnicodeError as exc:
        raise EPUBError("INVALID_CSS", "Stylesheet must be UTF-8") from exc
    rules, encoding = css.parse_stylesheet_bytes(data)
    if encoding.name != "utf-8" or any(rule.type == "error" for rule in rules):
        raise EPUBError("INVALID_CSS", "Stylesheet must be valid UTF-8 CSS")


def publication_resources(
    request: CreateRequest,
    reader: Callable[[str, str, int, str], tuple[Path, bytes]] = read_input,
) -> tuple[dict[str, bytes], list[tuple[Path, str]]]:
    if not request.title.strip() or not request.language.strip():
        raise EPUBError("INVALID_METADATA", "Title and language must not be blank")
    if request.identifier is not None and not request.identifier.strip():
        raise EPUBError("INVALID_METADATA", "Identifier must not be blank")
    if any(not creator.strip() for creator in request.creators):
        raise EPUBError("INVALID_METADATA", "Creator must not be blank")
    fixed = request.layout == "pre-paginated"
    viewports = [chapter.viewport for chapter in request.chapters]
    if request.cover is not None:
        viewports.append(request.cover.viewport)
    if any((viewport is not None) != fixed for viewport in viewports):
        raise EPUBError(
            "INVALID_VIEWPORT",
            "Fixed-layout pages require explicit viewports; reflowable pages do not",
        )
    previous_depth = -1
    for chapter in request.chapters:
        if chapter.nav_depth > previous_depth + 1:
            raise EPUBError(
                "INVALID_NAVIGATION", "Navigation depth must increase by at most one"
            )
        previous_depth = chapter.nav_depth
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
    for field in request.metadata:
        if not field.value.strip():
            raise EPUBError("INVALID_METADATA", "Metadata value must not be blank")
        element(metadata, DC + field.field, field.value)
    element(
        metadata,
        OPF + "meta",
        datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        property="dcterms:modified",
    )
    if fixed:
        element(metadata, OPF + "meta", "pre-paginated", property="rendition:layout")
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
        source, data = reader(image.source, image.sha256, MAX_IMAGE_BYTES, "Image")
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
        stylesheet_names: set[str] = set()
        for index, stylesheet in enumerate(request.stylesheets, 1):
            if stylesheet.filename.casefold() in stylesheet_names:
                raise EPUBError("OUTPUT_CONFLICT", "Duplicate stylesheet filename")
            stylesheet_names.add(stylesheet.filename.casefold())
            source, data = reader(
                stylesheet.source, stylesheet.sha256, MAX_XML_BYTES, "Stylesheet"
            )
            validate_stylesheet(data)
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
    if request.fonts:
        from epubkit.tools.fonts.core import FONT_FORMAT_MEDIA, verify_embedding_font

        font_names: set[str] = set()
        for index, font in enumerate(request.fonts, 1):
            if font.filename.casefold() in font_names:
                raise EPUBError("OUTPUT_CONFLICT", "Duplicate font filename")
            font_names.add(font.filename.casefold())
            source, data = reader(font.source, font.sha256, MAX_XML_BYTES, "Font")
            format = Path(font.filename).suffix[1:]
            verify_embedding_font(data, format)
            total += len(data)
            if total > MAX_IMPORT_BYTES:
                raise EPUBError(
                    "RESOURCE_LIMIT", "Publication import exceeds byte limit"
                )
            inputs.append((source, font.sha256))
            href = "fonts/" + font.filename
            element(
                manifest,
                OPF + "item",
                id=f"font-{index}",
                href=href,
                **{"media-type": FONT_FORMAT_MEDIA[format]},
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
        cover_data = xml_bytes(cover_root)
        if cover.viewport is not None:
            cover_data = add_viewport(cover_data, cover.viewport)
        resources["EPUB/cover.xhtml"] = cover_data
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
    nav_lists = [ordered]
    previous_items: list[Any] = []
    for index, chapter in enumerate(request.chapters, 1):
        if not chapter.title.strip():
            raise EPUBError("INVALID_METADATA", "Chapter title must not be blank")
        filename = chapter.filename or f"chapter-{index:04d}.xhtml"
        if filename.casefold() in filenames:
            raise EPUBError("OUTPUT_CONFLICT", "Duplicate chapter filename")
        filenames.add(filename.casefold())
        source, data = reader(chapter.source, chapter.sha256, MAX_XML_BYTES, "Chapter")
        imported = import_chapter(chapter, data, request.language)
        if chapter.viewport is not None:
            imported = add_viewport(imported, chapter.viewport)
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
        depth = chapter.nav_depth
        if depth == len(nav_lists):
            nav_lists.append(element(previous_items[-1], XHTML + "ol"))
        else:
            nav_lists = nav_lists[: depth + 1]
        previous_items = previous_items[:depth]
        item = element(nav_lists[depth], XHTML + "li")
        element(item, XHTML + "a", chapter.title, href=href)
        previous_items.append(item)
    resources["META-INF/container.xml"] = xml_bytes(container)
    resources[PACKAGE_PATH] = xml_bytes(root)
    resources["EPUB/nav.xhtml"] = xml_bytes(nav_root)
    return resources, inputs


def build_publication(
    request: CreateRequest, candidate: Path
) -> list[tuple[Path, str]]:
    resources, inputs = publication_resources(request)
    write_candidate(None, candidate, {}, additions=resources)
    return inputs


def create(
    request: CreateRequest,
    *,
    prepare: bool = False,
    preview_binding: tuple[Contract, list[tuple[Path, str]]] | None = None,
    extra_change: Change | None = None,
) -> EditResult:
    from epubkit.tools.resources.references import ReferenceScan

    output = output_path(request.output)
    with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
        candidate = Path(temporary) / "candidate.epub"
        inputs = build_publication(request, candidate)
        with ZipFile(candidate) as archive:
            check_archive(archive)
            scan = ReferenceScan(
                Package(archive), reject_external=True, allow_static_hyperlinks=False
            )
            scan.run()
            if scan.issues:
                raise EPUBError(
                    "INCOMPLETE_REFERENCES",
                    "Imported content contains unresolved references",
                    {"issues": scan.issues},
                )

        def verify_inputs() -> None:
            verify_input_digests(inputs, "Input source changed during creation")

        result = EditResult(
            path=str(output),
            changed=True,
            version="3.0",
            validated=False,
            changes=[
                Change(field="publication.create", before=None, after=request.title)
            ],
        )
        if extra_change is not None:
            result.changes.append(extra_change)
        if prepare:
            from epubkit.preview import store_preview

            verify_inputs()
            if preview_binding is not None:
                plan, fingerprints = preview_binding
                verify_input_digests(fingerprints, "Draft changed during preparation")
                return store_preview(candidate, result, plan, fingerprints)
            return store_preview(candidate, result, request, inputs)
        return mark_published(
            result, validate_and_publish(candidate, output, verify_inputs)
        )
