from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zipfile import ZipFile

from epubkit import models
from epubkit.book import archive as storage
from epubkit.book import package
from epubkit.book.archive import MAX_XML_BYTES
from epubkit.book.package import OPF, Package, etree
from epubkit.models import Change, Contract, EPUBError
from epubkit.models.base import reject_if
from epubkit.publication.atomic import mark_published, output_path, validate_and_publish
from epubkit.tools.content.document import XHTML
from epubkit.tools.content.importer import (
    EPUB_NS,
    XML_LANG,
    add_viewport,
    document,
    element,
    import_chapter,
)
from epubkit.tools.css.syntax import validate_stylesheet
from epubkit.tools.resources.images import MAX_IMAGE_BYTES, verify_image

PACKAGE_PATH = "EPUB/book.opf"
MAX_IMPORT_BYTES = 128 * 1024**2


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
    archive: ZipFile,
    reader: Callable[[str, str, int, str], tuple[Path, bytes]] = storage.read_input,
    *,
    validated_xhtml: set[str] | None = None,
) -> list[tuple[Path, str]]:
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
        reject_if(not field.value.strip(), "INVALID_METADATA", "Metadata value must not be blank")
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
    inputs: list[tuple[Path, str]] = []
    total = 0

    def track(source: Path, digest: str, size: int) -> None:
        nonlocal total
        total += size
        if total > MAX_IMPORT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Publication import exceeds byte limit")
        inputs.append((source, digest))

    def page(identifier: str, href: str, data: bytes, title: str, parent: Any) -> None:
        storage.write_member(archive, "EPUB/" + href, data)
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
            storage.write_member(archive, "EPUB/" + href, data)
            del data
    if request.cover is not None:
        cover = request.cover
        if not any(image.filename == cover.filename for image in request.images):
            raise EPUBError("INVALID_COVER", "Cover must name an imported image exactly")
        reject_if(not cover.title.strip(), "INVALID_METADATA", "Cover title must not be blank")
        cover_root, cover_body = document(cover.title, request.language)
        element(cover_body, XHTML + "img", src="images/" + cover.filename, alt=cover.alt)
        if cover.viewport is not None:
            add_viewport(cover_root, cover.viewport)
        page("cover-page", "cover.xhtml", package.xml_bytes(cover_root), cover.title, ordered)
    filenames: set[str] = set()
    nav_lists = [ordered]
    for index, chapter in enumerate(request.chapters, 1):
        reject_if(not chapter.title.strip(), "INVALID_METADATA", "Chapter title must not be blank")
        filename = chapter.filename or f"chapter-{index:04d}.xhtml"
        reject_if(filename.casefold() in filenames, "OUTPUT_CONFLICT", "Duplicate chapter filename")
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
        del data, imported
    storage.write_member(archive, "META-INF/container.xml", package.xml_bytes(container))
    storage.write_member(archive, PACKAGE_PATH, package.xml_bytes(root))
    storage.write_member(archive, "EPUB/nav.xhtml", package.xml_bytes(nav_root))
    return inputs


def create(request: models.CreateRequest, *, prepare: bool = False) -> models.EditResult:
    output = output_path(request.output)
    with storage.candidate_path(output) as candidate:
        with storage.candidate_zip(candidate) as archive:
            inputs = publication_resources(request, archive)
        return finish_creation(candidate, output, request, request.title, inputs, prepare=prepare)


def finish_creation(
    candidate: Path,
    output: Path,
    request: Contract,
    title: str,
    inputs: list[tuple[Path, str]],
    *,
    prepare: bool,
    extra_change: Change | None = None,
) -> models.EditResult:
    from epubkit.tools.resources.references import ReferenceScan

    with ZipFile(candidate) as archive:
        storage.check_archive(archive)
        ReferenceScan(Package(archive)).checked("Imported content contains unresolved references")

    def verify_inputs() -> None:
        storage.verify_input_digests(inputs, "Input source changed during creation")

    result = models.EditResult(
        path=str(output),
        changed=True,
        version="3.0",
        validated=False,
        changes=[Change(field="publication.create", before=None, after=title)],
    )
    if extra_change is not None:
        result.changes.append(extra_change)
    if prepare:
        from epubkit.preview import store_preview

        verify_inputs()
        return store_preview(candidate, result, request, inputs)
    return mark_published(result, validate_and_publish(candidate, output, verify_inputs))
