import posixpath
from typing import Any
from urllib.parse import urlsplit

from epubkit.book.archive import MAX_XML_BYTES, has_member
from epubkit.book.package import DC, OPF, Package, etree, read_resource_xml, xml_parser
from epubkit.book.paths import decode_fragment, relative_href, resolve_resource
from epubkit.models import Change, EPUBError
from epubkit.tools.content.document import XHTML, read_document
from epubkit.tools.navigation import EPUB_TYPE, NCX

XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
XSI_TYPE = "{http://www.w3.org/2001/XMLSchema-instance}type"
DCTERMS = "http://purl.org/dc/terms/"
SVG = "{http://www.w3.org/2000/svg}"


def require(
    condition: bool,
    message: str,
    *,
    stage: str | None = None,
    resource: str | None = None,
) -> None:
    if not condition:
        details: dict[str, object] = {
            key: value
            for key, value in (("stage", stage), ("resource", resource))
            if value is not None
        }
        raise EPUBError("UPGRADE_REQUIRED_REPAIR", message, details or None)


def identifier(package: Package, prefix: str) -> str:
    ids = set(package.tree.xpath("//@id | //@xml:id"))
    index = 1
    while f"{prefix}-{index}" in ids:
        index += 1
    return f"{prefix}-{index}"


def local_link(package: Package, source: str, destination: str, href: str) -> str:
    try:
        if any(ord(char) <= 32 or ord(char) == 127 for char in href):
            raise ValueError("Whitespace or control character")
        parsed = urlsplit(href)
        if parsed.scheme or parsed.netloc or parsed.query or not parsed.path:
            raise ValueError("Expected a local document URI")
        decode_fragment(parsed.fragment)
        target = resolve_resource(source, parsed.path)
    except (EPUBError, ValueError) as exc:
        raise EPUBError(
            "UPGRADE_REQUIRED_REPAIR",
            f"Unsupported legacy navigation URI in {source}: {href!r}",
            {"stage": "navigation", "resource": source, "href": href[:4096]},
        ) from exc
    require(
        has_member(package.archive, target)
        and not package.archive.getinfo(target).is_dir(),
        "Legacy navigation target is missing",
        stage="navigation",
        resource=source,
    )
    return relative_href(destination, target) + (
        "#" + parsed.fragment if parsed.fragment else ""
    )


def nav_label(point: Any) -> str:
    labels = point.findall(f"{NCX}navLabel/{NCX}text")
    require(
        len(labels) == 1
        and len(labels[0]) == 0
        and bool((labels[0].text or "").strip()),
        "Legacy navigation requires a single plain label",
    )
    return labels[0].text


def append_points(
    package: Package,
    source: str,
    destination: str,
    parent: Any,
    ordered: Any,
    tag: str,
    depth: int = 0,
) -> None:
    require(depth <= 64, "Legacy navigation is too deeply nested")
    points = parent.findall(NCX + tag)
    require(bool(points), "Legacy navigation list is empty")
    for point in points:
        contents = point.findall(NCX + "content")
        require(
            len(contents) == 1 and bool(contents[0].get("src")),
            "Ambiguous legacy navigation link",
        )
        item = etree.SubElement(ordered, XHTML + "li")
        anchor = etree.SubElement(
            item,
            XHTML + "a",
            href=local_link(package, source, destination, contents[0].get("src")),
        )
        anchor.text = nav_label(point)
        if point.findall(NCX + "navPoint"):
            require(tag == "navPoint", "Unexpected nested legacy navigation")
            append_points(
                package,
                source,
                destination,
                point,
                etree.SubElement(item, XHTML + "ol"),
                tag,
                depth + 1,
            )


def migrate_metadata_type(package: Package, node: Any) -> None:
    value = node.get(XSI_TYPE)
    if value is None:
        return
    prefix, separator, local = value.partition(":")
    require(
        bool(separator) and node.nsmap.get(prefix) == DCTERMS,
        f"Unsupported legacy metadata xsi:type: {value!r}",
    )
    text = node.text or ""
    require(bool(text.strip()) and len(node) == 0, "Invalid typed legacy metadata")
    if node.tag == DC + "subject" and local == "LCC":
        if node.get("id") is None:
            node.set("id", identifier(package, "legacy-meta"))
        for prop, content in (("authority", "LCC"), ("term", text)):
            refinement = etree.SubElement(
                package.metadata,
                OPF + "meta",
                property=prop,
                refines="#" + node.get("id"),
            )
            refinement.text = content
    elif node.tag == DC + "subject" and local == "LCSH":
        typed = etree.SubElement(
            package.metadata,
            OPF + "meta",
            property="dcterms:subject",
            scheme="dcterms:LCSH",
        )
        typed.text = text
        if node.get(XML_LANG) is not None:
            typed.set(XML_LANG, node.get(XML_LANG))
    elif (node.tag == DC + "date" and local == "W3CDTF") or (
        node.tag == DC + "language" and local in {"RFC4646", "RFC5646"}
    ):
        pass
    else:
        raise EPUBError(
            "UPGRADE_REQUIRED_REPAIR",
            f"Unsupported legacy metadata xsi:type: {value!r} on {node.tag}",
        )
    del node.attrib[XSI_TYPE]


def migrate_metadata(package: Package) -> None:
    root = package.tree.getroot()
    uid = root.get("unique-identifier")
    ids = [
        node
        for node in package.metadata.findall(DC + "identifier")
        if node.get("id") == uid and bool((node.text or "").strip())
    ]
    require(bool(uid) and len(ids) == 1, "Missing or ambiguous unique identifier")
    for field in ("title", "language"):
        require(
            any(
                (node.text or "").strip()
                for node in package.metadata.findall(DC + field)
            ),
            f"Required legacy metadata missing: {field}",
        )
    cover = package.cover()
    if cover is not None:
        matching = [
            item
            for item in package.manifest_items().values()
            if package.manifest_resource(item) == cover.resource
        ]
        require(len(matching) == 1, "Ambiguous legacy cover")
        item = matching[0]
        item.set(
            "properties",
            " ".join(
                dict.fromkeys([*item.get("properties", "").split(), "cover-image"])
            ),
        )
    legacy_source_id = None
    for node in list(package.metadata):
        if not isinstance(node.tag, str) or not node.tag.startswith(DC):
            continue
        migrate_metadata_type(package, node)
        for attribute in list(node.attrib):
            if not attribute.startswith(OPF):
                continue
            value = node.get(attribute)
            local = attribute[len(OPF) :]
            if local in {"role", "file-as"}:
                if node.get("id") is None:
                    node.set("id", identifier(package, "legacy-meta"))
                refinement = etree.SubElement(
                    package.metadata,
                    OPF + "meta",
                    property=local,
                    refines="#" + node.get("id"),
                )
                if local == "role":
                    refinement.set("scheme", "marc:relators")
                refinement.text = value
            elif (
                local == "event" and node.tag == DC + "date" and value == "publication"
            ):
                require(
                    bool((node.text or "").strip()),
                    "Empty legacy publication date",
                )
            elif (
                local == "event"
                and node.tag == DC + "date"
                and value in {"creation", "conversion"}
            ):
                require(
                    bool((node.text or "").strip()) and len(node) == 0,
                    "Invalid legacy creation or conversion date",
                )
                node.tag = OPF + "meta"
                node.set("property", "dcterms:created")
            elif (
                local == "event" and node.tag == DC + "date" and value == "modification"
            ):
                require(
                    bool((node.text or "").strip()) and len(node) == 0,
                    "Invalid legacy modification date",
                )
                if legacy_source_id is None:
                    legacy_source_id = identifier(package, "legacy-source")
                    source = etree.SubElement(
                        package.metadata, DC + "source", id=legacy_source_id
                    )
                    source.text = ids[0].text
                node.tag = OPF + "meta"
                node.set("property", "schema:dateModified")
                node.set("refines", "#" + legacy_source_id)
            elif (
                local == "scheme"
                and node.tag == DC + "identifier"
                and isinstance(value, str)
                and value.lower() == "isbn"
            ):
                if node.get("id") is None:
                    node.set("id", identifier(package, "legacy-meta"))
                digits = (
                    (node.text or "")
                    .removeprefix("urn:isbn:")
                    .replace("-", "")
                    .replace(" ", "")
                )
                require(
                    (
                        len(digits) == 10
                        and digits[:9].isdigit()
                        and (digits[-1].isdigit() or digits[-1].upper() == "X")
                    )
                    or (len(digits) == 13 and digits.isdigit()),
                    "Unrecognized ISBN identifier scheme",
                )
                refinement = etree.SubElement(
                    package.metadata,
                    OPF + "meta",
                    property="identifier-type",
                    refines="#" + node.get("id"),
                    scheme="onix:codelist5",
                )
                refinement.text = "02" if len(digits) == 10 else "15"
            elif (
                local == "scheme"
                and node.tag == DC + "identifier"
                and isinstance(value, str)
                and value.lower() in {"uri", "url", "urn", "uuid"}
            ):
                identifier_value = (node.text or "").strip()
                parsed = urlsplit(identifier_value)
                require(
                    bool(parsed.scheme)
                    and not any(char.isspace() for char in identifier_value)
                    and (
                        value.lower() not in {"urn", "uuid"}
                        or parsed.scheme.lower() in {"urn", "uuid"}
                    ),
                    f"Invalid legacy {value} identifier",
                )
                if node.get("id") is None:
                    node.set("id", identifier(package, "legacy-meta"))
                refinement = etree.SubElement(
                    package.metadata,
                    OPF + "meta",
                    property="identifier-type",
                    refines="#" + node.get("id"),
                )
                refinement.text = value
            else:
                raise EPUBError(
                    "UPGRADE_REQUIRED_REPAIR",
                    f"Unsupported legacy metadata attribute: {local}={value!r}",
                )
            del node.attrib[attribute]
    modified = package.metadata.xpath(
        "./opf:meta[@property='dcterms:modified' and not(@refines)]",
        namespaces={"opf": OPF[1:-1]},
    )
    require(len(modified) <= 1, "Ambiguous modification timestamp")
    if not modified:
        etree.SubElement(package.metadata, OPF + "meta", property="dcterms:modified")


def normalize_xhtml(
    package: Package, overlay: dict[str, bytes], titles: dict[str, set[str]]
) -> list[Change]:
    parser = xml_parser()
    changes = []
    total = 0
    items = package.manifest_items()
    for document in package.documents():
        resource = document.resource
        total += package.archive.getinfo(resource).file_size
        require(total <= 128 * 1024**2, "Legacy XHTML exceeds migration scan limit")
        try:
            tree = read_document(package, resource, parser)
        except EPUBError as exc:
            exc.details = {"stage": "xhtml", **(exc.details or {})}
            raise
        info = tree.docinfo
        root = tree.getroot()
        old_doctype = info.doctype
        language = root.get(XML_LANG)
        html_language = root.get("lang")
        require(
            language is None or html_language is None or language == html_language,
            f"Conflicting language attributes in {resource}",
        )
        legacy_doctype = bool(info.public_id or info.system_url)
        if language is not None and html_language is None:
            root.set("lang", language)
            changes.append(
                Change(
                    field="publication.xhtml_lang",
                    before=None,
                    after=language,
                    resource=resource,
                )
            )
        elif html_language is not None and language is None:
            root.set(XML_LANG, html_language)
            changes.append(
                Change(
                    field="publication.xhtml_xml_lang",
                    before=None,
                    after=html_language,
                    resource=resource,
                )
            )
        changed = (language is None) != (html_language is None)
        title_nodes = root.findall(f"{XHTML}head/{XHTML}title")
        if (
            len(title_nodes) == 1
            and len(title_nodes[0]) == 0
            and not (title_nodes[0].text or "").strip()
        ):
            labels = titles.get(resource, set())
            require(
                len(labels) == 1,
                "Empty XHTML title requires an unambiguous authored NCX label",
                stage="xhtml",
                resource=resource,
            )
            title = next(iter(labels))
            before = title_nodes[0].text
            title_nodes[0].text = title
            changes.append(
                Change(
                    field="publication.xhtml_title",
                    before=before,
                    after=title,
                    resource=resource,
                )
            )
            changed = True
        if next(root.iter(SVG + "svg"), None) is not None:
            item = items[document.id]
            properties = item.get("properties", "").split()
            if "svg" not in properties:
                before = item.get("properties")
                after = " ".join([*properties, "svg"])
                item.set("properties", after)
                changes.append(
                    Change(
                        field="publication.manifest_properties",
                        before=before,
                        after=after,
                        resource=resource,
                    )
                )
        for table in root.iter(XHTML + "table"):
            summary = table.get("summary")
            if summary is None:
                continue
            existing = table.get("aria-description")
            require(
                not summary.strip() or existing is None or existing == summary,
                f"Conflicting table summary and aria-description in {resource}",
            )
            if summary.strip():
                table.set("aria-description", summary)
            del table.attrib["summary"]
            changes.append(
                Change(
                    field="publication.table_summary",
                    before=summary,
                    after=summary if summary.strip() else None,
                    resource=resource,
                )
            )
            changed = True
        if not changed and not legacy_doctype:
            continue
        if legacy_doctype:
            info.clear()
            changes.append(
                Change(
                    field="publication.xhtml_doctype",
                    before=old_doctype,
                    after="<!DOCTYPE html>",
                    resource=resource,
                )
            )
        data = etree.tostring(
            tree,
            encoding="UTF-8",
            xml_declaration=True,
            doctype="<!DOCTYPE html>" if legacy_doctype else old_doctype or None,
        )
        require(len(data) <= MAX_XML_BYTES, "Migrated XHTML exceeds XML limit")
        overlay[resource] = data
    return changes


def upgrade(
    package: Package, additions: dict[str, bytes], overlay: dict[str, bytes]
) -> list[Change]:
    if package.version == "3.0":
        return []
    require(not package.protected, "Protected legacy publication")
    require(not package.tree.xpath("//@xml:base"), "Legacy package uses xml:base")
    require(
        not any(item.issue for item in package.resources()),
        "Unresolved legacy manifest",
    )
    spine = package.spine_node()
    items = package.manifest_items()
    toc = spine.get("toc")
    require(
        bool(toc)
        and toc in items
        and items[toc].get("media-type") == "application/x-dtbncx+xml",
        "Legacy publication requires a declared NCX",
        stage="package",
        resource=package.path,
    )
    source = package.manifest_resource(items[toc])
    try:
        tree = read_resource_xml(package.archive, source, ncx=True)
    except EPUBError as exc:
        exc.details = {"stage": "navigation", **(exc.details or {})}
        raise
    require(
        tree.getroot().tag == NCX + "ncx" and not tree.xpath("//@xml:base"),
        "Unsupported legacy NCX structure",
        stage="navigation",
        resource=source,
    )
    maps = tree.getroot().findall(NCX + "navMap")
    require(
        len(maps) == 1,
        "Legacy NCX requires one navMap",
        stage="navigation",
        resource=source,
    )
    require(
        not any("nav" in item.get("properties", "").split() for item in items.values()),
        "Ambiguous existing navigation document",
    )
    require(
        not tree.getroot().findall(NCX + "navList"),
        "Custom NCX navigation lists require explicit migration",
    )
    titles: dict[str, set[str]] = {}
    for point in maps[0].iter(NCX + "navPoint"):
        contents = point.findall(NCX + "content")
        if len(contents) == 1 and contents[0].get("src"):
            href = contents[0].get("src")
            local_link(package, source, source, href)
            parsed = urlsplit(href)
            if not parsed.fragment:
                resource = resolve_resource(source, parsed.path)
                titles.setdefault(resource, set()).add(nav_label(point))
    changes = normalize_xhtml(package, overlay, titles)
    try:
        migrate_metadata(package)
    except EPUBError as exc:
        exc.details = {
            "stage": "metadata",
            "resource": package.path,
            **(exc.details or {}),
        }
        raise
    directory = posixpath.dirname(source)
    index = 1
    destination = posixpath.join(directory, "epubkit-nav.xhtml")
    existing_paths = {name.casefold() for name in package.archive.namelist()}
    while destination.casefold() in existing_paths:
        index += 1
        destination = posixpath.join(directory, f"epubkit-nav-{index}.xhtml")
    language = next(
        node.text
        for node in package.metadata.findall(DC + "language")
        if (node.text or "").strip()
    )
    root = etree.Element(
        XHTML + "html", nsmap={None: XHTML[1:-1], "epub": EPUB_TYPE[1:].split("}")[0]}
    )
    root.set("lang", language)
    root.set(XML_LANG, language)
    head = etree.SubElement(root, XHTML + "head")
    etree.SubElement(head, XHTML + "title").text = "Contents"
    body = etree.SubElement(root, XHTML + "body")
    nav = etree.SubElement(body, XHTML + "nav", attrib={EPUB_TYPE: "toc"})
    append_points(
        package,
        source,
        destination,
        maps[0],
        etree.SubElement(nav, XHTML + "ol"),
        "navPoint",
    )
    pages = tree.getroot().findall(NCX + "pageList")
    require(
        len(pages) <= 1,
        "Ambiguous legacy page list",
        stage="navigation",
        resource=source,
    )
    if pages:
        nav = etree.SubElement(body, XHTML + "nav", attrib={EPUB_TYPE: "page-list"})
        append_points(
            package,
            source,
            destination,
            pages[0],
            etree.SubElement(nav, XHTML + "ol"),
            "pageTarget",
        )
    guide = package.tree.getroot().find(OPF + "guide")
    if guide is not None:
        mapping = {
            "cover": "cover",
            "toc": "toc",
            "text": "bodymatter",
            "title-page": "titlepage",
            "copyright-page": "copyright-page",
            "index": "index",
            "glossary": "glossary",
            "bibliography": "bibliography",
            "preface": "preface",
            "acknowledgements": "acknowledgments",
            "dedication": "dedication",
            "foreword": "foreword",
        }
        references = guide.findall(OPF + "reference")
        if references:
            nav = etree.SubElement(body, XHTML + "nav", attrib={EPUB_TYPE: "landmarks"})
            ordered = etree.SubElement(nav, XHTML + "ol")
            for ref in references:
                kind = mapping.get(ref.get("type"))
                require(
                    kind is not None
                    and bool(ref.get("title"))
                    and bool(ref.get("href")),
                    "Guide entry requires explicit landmark mapping",
                )
                item = etree.SubElement(ordered, XHTML + "li")
                link = etree.SubElement(
                    item,
                    XHTML + "a",
                    attrib={
                        EPUB_TYPE: kind,
                        "href": local_link(
                            package, package.path, destination, ref.get("href")
                        ),
                    },
                )
                link.text = ref.get("title")
    nav_id = identifier(package, "epubkit-nav")
    package.add_manifest_resource(destination, nav_id, "application/xhtml+xml")
    package.manifest_items()[nav_id].set("properties", "nav")
    data = etree.tostring(
        root, encoding="UTF-8", xml_declaration=True, doctype="<!DOCTYPE html>"
    )
    require(len(data) <= MAX_XML_BYTES, "Migrated navigation exceeds XML limit")
    additions[destination] = data
    package.tree.getroot().set("version", "3.0")
    package.version = "3.0"
    package.dirty = True
    changes.append(
        Change(
            field="publication.upgrade",
            before="EPUB 2",
            after="EPUB 3.3",
            resource=destination,
        )
    )
    return changes
