from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from uuid import uuid4
from zipfile import ZipFile

from epubkit import models
from epubkit.book import package
from epubkit.book.archive import (
    MAX_XML_BYTES,
    check_archive,
    read_input,
    verify_input_digests,
    write_candidate,
)
from epubkit.book.package import OPF, Package, etree
from epubkit.jsonio import load_json
from epubkit.models import Change, Contract, EPUBError
from epubkit.models.base import name_set
from epubkit.publication.atomic import mark_published, output_path, validate_and_publish
from epubkit.tools.content.document import XHTML, parse_document
from epubkit.tools.css.syntax import validate_stylesheet
from epubkit.tools.resources.images import MAX_IMAGE_BYTES, verify_image

EPUB_NS = "http://www.idpf.org/2007/ops"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
PACKAGE_PATH = "EPUB/book.opf"
MAX_IMPORT_BYTES = 128 * 1024**2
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
    if len(root.findall(XHTML + "body")) != 1:
        raise EPUBError("INVALID_HTML", "Expected one body")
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
        if len(existing) != 1 or sorted(parts) != [("height", height), ("width", width)]:
            raise EPUBError(
                "INVALID_VIEWPORT", "Existing viewport differs from explicit dimensions"
            )
        return False
    element(head, XHTML + "meta", name="viewport", content=content)
    return True


def validate_asset(
    asset: models.CreateImage | models.CreateFont | models.CreateStylesheet, data: bytes
) -> tuple[str, str]:
    if isinstance(asset, models.CreateImage):
        media = package.IMAGE_TYPES[Path(asset.filename).suffix]
        verify_image(data, media)
        return "images/" + asset.filename, media
    if isinstance(asset, models.CreateFont):
        from epubkit.tools.fonts.core import verify_embedding_font

        format = Path(asset.filename).suffix[1:]
        verify_embedding_font(data, format)
        return "fonts/" + asset.filename, package.FONT_FORMAT_MEDIA[format]
    validate_stylesheet(data)
    return "styles/" + asset.filename, "text/css"


def publication_resources(
    request: models.CreateRequest,
    reader: Callable[[str, str, int, str], tuple[Path, bytes]] = read_input,
    *,
    validated_xhtml: set[str] | None = None,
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
            raise EPUBError("INVALID_NAVIGATION", "Navigation depth must increase by at most one")
        previous_depth = chapter.nav_depth
    container = etree.Element(
        package.OCF + "container", nsmap={None: package.OCF[1:-1]}, version="1.0"
    )
    roots = element(container, package.OCF + "rootfiles")
    element(
        roots,
        package.OCF + "rootfile",
        **{"full-path": PACKAGE_PATH, "media-type": "application/oebps-package+xml"},
    )
    root = etree.Element(
        OPF + "package",
        nsmap={None: OPF[1:-1], "dc": package.DC[1:-1]},
        attrib={"version": "3.0", "unique-identifier": "uid", XML_LANG: request.language},
    )
    metadata = element(root, OPF + "metadata")
    element(
        metadata, package.DC + "identifier", request.identifier or f"urn:uuid:{uuid4()}", id="uid"
    )
    element(metadata, package.DC + "title", request.title)
    element(metadata, package.DC + "language", request.language)
    for creator in request.creators:
        element(metadata, package.DC + "creator", creator)
    for field in request.metadata:
        if not field.value.strip():
            raise EPUBError("INVALID_METADATA", "Metadata value must not be blank")
        if ":" in field.field:
            element(metadata, OPF + "meta", field.value, property=field.field)
        else:
            element(metadata, package.DC + field.field, field.value)
    element(
        metadata,
        OPF + "meta",
        datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        property="dcterms:modified",
    )
    if fixed:
        element(metadata, OPF + "meta", "pre-paginated", property="rendition:layout")
    manifest = element(root, OPF + "manifest")

    def manifest_item(
        identifier: str, href: str, media: str = "application/xhtml+xml", **properties: str
    ) -> Any:
        return element(
            manifest, OPF + "item", id=identifier, href=href, **properties, **{"media-type": media}
        )

    manifest_item("nav", "nav.xhtml", properties="nav")
    spine = element(root, OPF + "spine")
    nav_root, nav_body = document(request.title, request.language, nav=True)
    nav = element(nav_body, XHTML + "nav", **{f"{{{EPUB_NS}}}type": "toc"})
    element(nav, XHTML + "h1", request.title)
    ordered = element(nav, XHTML + "ol")
    resources: dict[str, bytes] = {}
    inputs: list[tuple[Path, str]] = []
    total = 0

    def track(source: Path, digest: str, size: int) -> None:
        nonlocal total
        total += size
        if total > MAX_IMPORT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Publication import exceeds byte limit")
        inputs.append((source, digest))

    def page(identifier: str, href: str, data: bytes, title: str, parent: Any) -> None:
        resources["EPUB/" + href] = data
        manifest_item(identifier, href)
        element(spine, OPF + "itemref", idref=identifier)
        item = element(parent, XHTML + "li")
        element(item, XHTML + "a", title, href=href)

    for label, assets, limit in (
        ("Image", request.images, MAX_IMAGE_BYTES),
        ("Stylesheet", request.stylesheets, MAX_XML_BYTES),
        ("Font", request.fonts, MAX_XML_BYTES),
    ):
        names: set[str] = set()
        for index, asset in enumerate(assets, 1):
            key = asset.filename.casefold()
            if key in names:
                raise EPUBError("OUTPUT_CONFLICT", f"Duplicate {label.lower()} filename")
            names.add(key)
            source, data = reader(asset.source, asset.sha256, limit, label)
            href, media = validate_asset(asset, data)
            track(source, asset.sha256, len(data))
            entry = manifest_item(f"{label.lower()}-{index}", href, media)
            if (
                isinstance(asset, models.CreateImage)
                and request.cover
                and request.cover.filename == asset.filename
            ):
                entry.set("properties", "cover-image")
            resources["EPUB/" + href] = data
    if request.cover is not None:
        cover = request.cover
        if not any(image.filename == cover.filename for image in request.images):
            raise EPUBError("INVALID_COVER", "Cover must name an imported image exactly")
        if not cover.title.strip():
            raise EPUBError("INVALID_METADATA", "Cover title must not be blank")
        cover_root, cover_body = document(cover.title, request.language)
        element(cover_body, XHTML + "img", src="images/" + cover.filename, alt=cover.alt)
        if cover.viewport is not None:
            add_viewport(cover_root, cover.viewport)
        page("cover-page", "cover.xhtml", package.xml_bytes(cover_root), cover.title, ordered)
    filenames: set[str] = set()
    nav_lists = [ordered]
    for index, chapter in enumerate(request.chapters, 1):
        if not chapter.title.strip():
            raise EPUBError("INVALID_METADATA", "Chapter title must not be blank")
        filename = chapter.filename or f"chapter-{index:04d}.xhtml"
        if filename.casefold() in filenames:
            raise EPUBError("OUTPUT_CONFLICT", "Duplicate chapter filename")
        filenames.add(filename.casefold())
        source, data = reader(chapter.source, chapter.sha256, MAX_XML_BYTES, "Chapter")
        if validated_xhtml is not None and chapter.format == "xhtml" and chapter.viewport is None:
            if chapter.sha256 not in validated_xhtml:
                import_chapter(chapter, data, request.language)
                validated_xhtml.add(chapter.sha256)
            imported = data
        else:
            imported = import_chapter(chapter, data, request.language)
        track(source, chapter.sha256, len(data) + len(imported))
        depth = chapter.nav_depth
        if depth == len(nav_lists):
            nav_lists.append(element(nav_lists[-1][-1], XHTML + "ol"))
        else:
            del nav_lists[depth + 1 :]
        page(f"chapter-{index}", f"text/{filename}", imported, chapter.title, nav_lists[-1])
    resources["META-INF/container.xml"] = package.xml_bytes(container)
    resources[PACKAGE_PATH] = package.xml_bytes(root)
    resources["EPUB/nav.xhtml"] = package.xml_bytes(nav_root)
    return resources, inputs


def build_publication(request: models.CreateRequest, candidate: Path) -> list[tuple[Path, str]]:
    resources, inputs = publication_resources(request)
    write_candidate(None, candidate, {}, additions=resources)
    return inputs


def create(
    request: models.CreateRequest,
    *,
    prepare: bool = False,
    preview_binding: tuple[Contract, list[tuple[Path, str]]] | None = None,
    extra_change: Change | None = None,
) -> models.EditResult:
    from epubkit.tools.resources.references import ReferenceScan

    output = output_path(request.output)
    with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
        candidate = Path(temporary) / "candidate.epub"
        inputs = build_publication(request, candidate)
        with ZipFile(candidate) as archive:
            check_archive(archive)
            scan = ReferenceScan(Package(archive))
            scan.run()
            scan.require_complete("Imported content contains unresolved references")

        def verify_inputs() -> None:
            verify_input_digests(inputs, "Input source changed during creation")

        result = models.EditResult(
            path=str(output),
            changed=True,
            version="3.0",
            validated=False,
            changes=[Change(field="publication.create", before=None, after=request.title)],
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
        return mark_published(result, validate_and_publish(candidate, output, verify_inputs))
