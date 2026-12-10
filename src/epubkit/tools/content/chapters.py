import posixpath
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from epubkit.book.archive import MAX_XML_BYTES, check_name, member_digest, read_input
from epubkit.book.package import OPF, Package, detach_node, etree, xml_bytes
from epubkit.book.paths import decode_fragment, relative_href, resolve_resource
from epubkit.models import (
    Change,
    ChapterAdd,
    ChapterMerge,
    ChapterRemove,
    ChapterSplit,
    CreateChapter,
    EPUBError,
    NodeMoveBetween,
)
from epubkit.publication.build import import_chapter
from epubkit.tools.content.document import (
    XHTML,
    ContentEdits,
    element_path,
    eligible,
    locate_element,
    node_sha256,
    read_document,
)
from epubkit.tools.navigation import (
    EPUB_TYPE,
    NCX,
    navigation_resources,
    ncx_nodes,
    read_navigation,
    section_list,
)
from epubkit.tools.resources.references import (
    ARIA_IDREF_ATTRIBUTES,
    XHTML_IDREF_ATTRIBUTES,
    ReferenceScan,
    check_references,
)


def flat_navigation(
    package: Package, expected: list[str], *, complex_navigation: bool = False
) -> tuple[Any, Any, str, Any]:
    if package.version != "3.0":
        raise EPUBError("UNSUPPORTED_VERSION", "Chapter structure edits require EPUB 3")
    spine = package.spine_node()
    order = package.reading_order()
    if [entry.idref for entry in order] != expected:
        raise EPUBError("STALE_TARGET", "Spine order differs from expectation")
    if len(set(expected)) != len(expected) or any(
        not entry.linear or entry.properties for entry in order
    ):
        raise EPUBError(
            "UNSUPPORTED_SPINE",
            "Expected unique linear spine entries without properties",
        )
    if (
        (spine.text or "").strip()
        or set(spine.attrib) - ({"toc"} if complex_navigation else set())
        or any(
            node.tag != OPF + "itemref"
            or set(node.attrib) - {"idref", "linear"}
            or len(node)
            or (node.text or "").strip()
            or (node.tail or "").strip()
            for node in spine
        )
    ):
        raise EPUBError("UNSUPPORTED_SPINE", "Complex spine structure is unsupported")
    navs = navigation_resources(package)
    if not complex_navigation and (
        len(navs) != 1 or next(iter(navs.values())) != "nav"
    ):
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Expected only EPUB 3 NAV")
    resource = next(path for path, kind in navs.items() if kind == "nav")
    tree = ContentEdits(package).document(resource)
    tocs = [
        node
        for node in tree.iter(XHTML + "nav")
        if "toc" in node.get(EPUB_TYPE, "").split()
    ]
    if len(tocs) != 1:
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Expected one toc")
    lists = tocs[0].findall(XHTML + "ol")
    if len(lists) != 1:
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Expected one flat toc list")
    ordered = lists[0]
    if complex_navigation:
        resources = [entry.resource for entry in order]
        primary = []
        targets = []
        for anchor in ordered.iter(XHTML + "a"):
            href = anchor.get("href")
            if not href:
                continue
            parsed = urlsplit(href)
            if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
                continue
            if not parsed.path:
                continue
            target = resolve_resource(resource, parsed.path)
            if target not in resources:
                continue
            item = anchor.getparent()
            if item.tag != XHTML + "li" or len(item.findall(XHTML + "a")) != 1:
                raise EPUBError("UNSUPPORTED_NAVIGATION", "Ambiguous primary TOC item")
            primary.append(item)
            targets.append(target)
        if targets != resources or resource in resources:
            raise EPUBError(
                "UNSUPPORTED_NAVIGATION",
                "Expected one primary whole-chapter TOC link per Spine item",
            )
        return spine, primary, resource, tree
    if len(ordered) != len(order) or (ordered.text or "").strip():
        raise EPUBError(
            "UNSUPPORTED_NAVIGATION", "TOC and Spine must correspond one-to-one"
        )
    for item, entry in zip(ordered, order, strict=True):
        if (
            item.tag != XHTML + "li"
            or item.attrib
            or len(item) != 1
            or (item.text or "").strip()
            or (item.tail or "").strip()
        ):
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Complex TOC item")
        anchor = item[0]
        if (
            anchor.tag != XHTML + "a"
            or set(anchor.attrib) != {"href"}
            or len(anchor)
            or (anchor.tail or "").strip()
            or resolve_resource(resource, anchor.get("href")) != entry.resource
            or entry.resource == resource
        ):
            raise EPUBError(
                "UNSUPPORTED_NAVIGATION", "Expected simple chapter links in Spine order"
            )
    return spine, ordered, resource, tree


def linked_ncx(package: Package, order: list[str]) -> tuple[str | None, Any, list[Any]]:
    resource = next(
        (path for path, kind in navigation_resources(package).items() if kind == "ncx"),
        None,
    )
    if resource is None:
        return None, None, []
    tree = read_navigation(ContentEdits(package), resource, "ncx")
    resources = [entry.resource for entry in package.reading_order()]
    primary = []
    targets = []
    for label, href, _ in ncx_nodes(tree):
        if not href:
            continue
        parsed = urlsplit(href)
        if parsed.scheme or parsed.netloc or parsed.query or not parsed.path:
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Unsupported NCX target URI")
        target = resolve_resource(resource, parsed.path)
        if parsed.fragment or target not in resources:
            continue
        primary.append(label.getparent().getparent())
        targets.append(target)
    if targets != resources or len(primary) != len(order):
        raise EPUBError(
            "UNSUPPORTED_NAVIGATION", "NCX primary entries must match Spine order"
        )
    points = ncx_targets(tree)
    for point in points:
        contents = point.findall(NCX + "content")
        if len(contents) != 1 or not contents[0].get("src"):
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Ambiguous NCX target")
    if any(point.get("playOrder") is not None for point in points) and any(
        not (point.get("playOrder") or "").isdigit() or int(point.get("playOrder")) < 1
        for point in points
    ):
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Inconsistent NCX playOrder")
    return resource, tree, primary


def ncx_targets(tree: Any) -> list[Any]:
    tags = {NCX + name for name in ("navPoint", "pageTarget", "navTarget")}
    return [node for node in tree.getroot().iter() if node.tag in tags]


def sync_ncx_order(
    tree: Any,
    resource: str,
    package: Package,
    chapters: dict[str, Any],
) -> None:
    root = tree.getroot()
    points = ncx_targets(tree)
    if any(point.get("playOrder") is not None for point in points):
        items = package.manifest_items()
        order = {
            resolve_resource(package.path, items[node.get("idref")].get("href")): index
            for index, node in enumerate(package.spine_node().findall(OPF + "itemref"))
        }
        positions: dict[str, dict[str, int]] = {}
        targets = []
        for point in points:
            href = point.find(NCX + "content").get("src")
            parsed = urlsplit(href)
            if parsed.scheme or parsed.netloc or parsed.query or not parsed.path:
                raise EPUBError("UNSUPPORTED_NAVIGATION", "Unsupported NCX target URI")
            target = resolve_resource(resource, parsed.path)
            if target not in order:
                raise EPUBError("UNSUPPORTED_NAVIGATION", "NCX target is outside Spine")
            try:
                fragment = decode_fragment(parsed.fragment)
            except ValueError as exc:
                raise EPUBError(
                    "UNSUPPORTED_NAVIGATION", "Invalid NCX fragment encoding"
                ) from exc
            position = -1
            if fragment:
                if target not in positions:
                    document = chapters.get(target)
                    if document is None:
                        document = read_document(package, target)
                    anchors: dict[str, int] = {}
                    for index, node in enumerate(document.getroot().iter()):
                        if not isinstance(node.tag, str):
                            continue
                        for attribute in (
                            "id",
                            "{http://www.w3.org/XML/1998/namespace}id",
                        ):
                            value = node.get(attribute)
                            if value is not None:
                                if value in anchors:
                                    raise EPUBError(
                                        "DUPLICATE_ID", "Ambiguous NCX anchor"
                                    )
                                anchors[value] = index
                    positions[target] = anchors
                if fragment not in positions[target]:
                    raise EPUBError("UNSUPPORTED_NAVIGATION", "Unresolved NCX fragment")
                position = positions[target][fragment]
            targets.append((order[target], position))
        ranks = {key: index + 1 for index, key in enumerate(sorted(set(targets)))}
        for point, key in zip(points, targets, strict=True):
            point.set("playOrder", str(ranks[key]))
    depths = [
        sum(1 for ancestor in point.iterancestors(NCX + "navPoint")) + 1
        for point in root.iter(NCX + "navPoint")
    ]
    metadata = root.xpath(
        "./ncx:head/ncx:meta[@name='dtb:depth']", namespaces={"ncx": NCX[1:-1]}
    )
    for node in metadata:
        node.set("content", str(max(depths, default=0)))


def split_ncx(tree: Any, resource: str, primary: Any, operation: ChapterSplit) -> None:
    ids = set(tree.xpath("//@id | //@xml:id"))
    identifier = operation.id
    if identifier in ids:
        raise EPUBError("DUPLICATE_ID", "Split NCX ID already exists")
    point = etree.Element(NCX + "navPoint", id=identifier)
    label = etree.SubElement(point, NCX + "navLabel")
    etree.SubElement(label, NCX + "text").text = operation.title
    etree.SubElement(
        point, NCX + "content", src=relative_href(resource, operation.destination)
    )
    moved = []
    for child in reversed(primary.findall(NCX + "navPoint")):
        contents = list(child.iter(NCX + "content"))
        if not contents or any(
            resolve_resource(resource, urlsplit(node.get("src")).path)
            != operation.destination
            for node in contents
        ):
            break
        moved.append(child)
    for child in reversed(moved):
        point.append(child)
    parent = primary.getparent()
    parent.insert(parent.index(primary) + 1, point)


def guarded_chapter_navigation(
    package: Package, order: list[str], expected: str | None
) -> tuple[Any, Any, str, Any]:
    if expected is not None and len(navigation_resources(package)) != 1:
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Complex editing requires NAV only")
    spine, entries, resource, tree = flat_navigation(
        package, order, complex_navigation=expected is not None
    )
    if expected is not None:
        actual = node_sha256(section_list(tree, "toc"))
        if expected != actual:
            raise EPUBError(
                "STALE_TARGET",
                "TOC digest differs",
                {"actual": {"navigation_sha256": actual}},
            )
    return spine, entries, resource, tree


def add_chapter(
    package: Package,
    operation: ChapterAdd,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
    inputs: list[tuple[Path, str]],
) -> Change:
    spine, ordered, nav_resource, tree = guarded_chapter_navigation(
        package, operation.expected_order, operation.navigation_sha256
    )
    check_references(package)
    if operation.position > len(spine) or not operation.resource.endswith(".xhtml"):
        raise EPUBError("INVALID_TARGET", "Invalid chapter position or extension")
    package.require_available_resource_path(operation.resource)
    if not operation.title.strip() or not operation.language.strip():
        raise EPUBError(
            "INVALID_METADATA", "Chapter title and language must not be blank"
        )
    source, data = read_input(
        operation.source, operation.sha256, MAX_XML_BYTES, "Chapter"
    )
    chapter = CreateChapter(
        title=operation.title,
        source=operation.source,
        sha256=operation.sha256,
        format=operation.format,
    )
    imported = import_chapter(chapter, data, operation.language)
    package.add_manifest_resource(
        operation.resource, operation.id, "application/xhtml+xml"
    )
    spine.insert(operation.position, etree.Element(OPF + "itemref", idref=operation.id))
    item = etree.Element(XHTML + "li")
    anchor = etree.SubElement(
        item, XHTML + "a", href=relative_href(nav_resource, operation.resource)
    )
    anchor.text = operation.title
    if operation.navigation_sha256 is None:
        ordered.insert(operation.position, item)
    elif operation.position < len(ordered):
        ordered[operation.position].addprevious(item)
    else:
        ordered[-1].addnext(item)
    overlay[nav_resource] = xml_bytes(tree)
    additions[operation.resource] = imported
    inputs.append((source, operation.sha256))
    return Change(
        field="chapter.add",
        before=None,
        after=operation.title,
        resource=operation.resource,
    )


def remove_chapter(
    package: Package,
    operation: ChapterRemove,
    overlay: dict[str, bytes],
    deletions: set[str],
) -> Change:
    spine, ordered, nav_resource, tree = guarded_chapter_navigation(
        package, operation.expected_order, operation.navigation_sha256
    )
    if len(spine) <= 1:
        raise EPUBError("REQUIRED_CHAPTER", "Cannot remove the last chapter")
    index, node = chapter_target(
        package,
        operation.resource,
        operation.expected_sha256,
        operation.expected_order,
        spine,
    )
    item = ordered[index]
    anchor = item.find(XHTML + "a")
    if anchor is None:
        raise EPUBError("INVALID_NAVIGATION", "Expected a primary chapter link")
    if "".join(anchor.itertext()) != operation.expected_label:
        raise EPUBError("STALE_TARGET", "Chapter label differs from expectation")
    scan = check_references(package, operation.resource)
    if operation.navigation_sha256 is None:
        expected = {
            (package.path, "href", node.get("href")),
            (nav_resource, "href", anchor.get("href")),
        }
        if (
            scan.matched_count != 2
            or {(ref.source, ref.attribute, ref.href) for ref in scan.references}
            != expected
        ):
            raise EPUBError(
                "REFERENCED_CHAPTER", "Chapter has additional incoming references"
            )
    else:
        links = list(item.iter(XHTML + "a"))
        if (
            any(
                not link.get("href")
                or not urlsplit(link.get("href")).path
                or resolve_resource(nav_resource, urlsplit(link.get("href")).path)
                != operation.resource
                for link in links
            )
            or scan.matched_count != len(links) + 1
        ):
            raise EPUBError(
                "REFERENCED_CHAPTER", "Chapter has other links or nested chapters"
            )
    node.getparent().remove(node)
    spine.remove(spine[index])
    parent = item.getparent()
    detach_node(item)
    if parent is not section_list(tree, "toc") and not parent.findall(XHTML + "li"):
        if len(parent) or parent.attrib or (parent.text or "").strip():
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Cannot discard list metadata")
        label = parent.getparent().find(XHTML + "span")
        if label is not None:
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Cannot leave an empty TOC group")
        detach_node(parent)
    package.dirty = True
    overlay[nav_resource] = xml_bytes(tree)
    deletions.add(operation.resource)
    return Change(
        field="chapter.remove",
        before=operation.expected_label,
        after=None,
        resource=operation.resource,
    )


def chapter_target(
    package: Package, resource: str, expected_digest: str, order: list[str], spine: Any
) -> tuple[int, Any]:
    matches = [item for item in package.resources() if item.resource == resource]
    if (
        len(matches) != 1
        or matches[0].media_type != "application/xhtml+xml"
        or matches[0].id not in order
    ):
        raise EPUBError("INVALID_TARGET", "Expected one declared Spine chapter")
    identifier = matches[0].id
    index = order.index(identifier)
    node = package.manifest_items()[identifier]
    if set(node.attrib) != {"id", "href", "media-type"} or len(node):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Chapter has additional manifest semantics"
        )
    if member_digest(package.archive, resource) != expected_digest:
        raise EPUBError("STALE_TARGET", "Chapter digest differs from expectation")
    for other in package.tree.iter():
        if other is node or other is spine[index] or not isinstance(other.tag, str):
            continue
        if any(
            identifier in value.replace("#", " ").split()
            for value in other.attrib.values()
        ):
            raise EPUBError(
                "REFERENCED_CHAPTER",
                "Chapter manifest ID has another package reference",
            )
    return index, node


def plain_chapter(
    package: Package,
    resource: str,
    expected_digest: str,
    order: list[str],
    spine: Any,
    scan: ReferenceScan | None,
) -> tuple[int, Any, Any]:
    index, node = chapter_target(package, resource, expected_digest, order, spine)
    if scan is not None and scan.counts[resource] != 2:
        raise EPUBError(
            "REFERENCED_CHAPTER", "Chapter has additional incoming references"
        )
    tree = read_document(package, resource)
    root = tree.getroot()
    head = root.find(XHTML + "head")
    body = root.find(XHTML + "body")
    if (
        (tree.docinfo.doctype and scan is not None)
        or tree.docinfo.public_id
        or tree.docinfo.system_url
        or root.getprevious() is not None
        or root.getnext() is not None
        or len(root) != 2
        or head is None
        or body is None
        or root[0] is not head
        or (root.text or "").strip()
        or (body.text or "").strip()
        or any((child.tail or "").strip() for child in root)
        or root.xpath(
            "./@id | ./@xml:id | ./h:head//@id | ./h:head//@xml:id | ./h:body/@id | ./h:body/@xml:id",
            namespaces={"h": XHTML[1:-1]},
        )
    ):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Expected simple XHTML head and block-only body"
        )
    return index, node, tree


def anchor_ids(node: Any) -> set[str]:
    return set(node.xpath("descendant-or-self::*/@id | descendant-or-self::*/@xml:id"))


def fragment_id(fragment: str, known: set[str]) -> str:
    try:
        value = decode_fragment(fragment)
    except ValueError as exc:
        raise EPUBError("UNSUPPORTED_URI", "Invalid chapter fragment encoding") from exc
    if value not in known or value.startswith("epubcfi("):
        raise EPUBError("UNSUPPORTED_URI", "Unresolved or unsupported chapter fragment")
    return value


def split_relocator(
    resource: str,
    destination: str,
    known: set[str],
    moved: set[str],
    body_nodes: set[Any],
    moved_nodes: set[Any],
) -> Callable[[str, str, str, str, str | None, Any], str]:
    def relocate(
        source: str,
        attribute: str,
        href: str,
        target: str,
        fragment: str | None,
        origin: Any,
    ) -> str:
        if target != resource:
            return href
        if attribute in ARIA_IDREF_ATTRIBUTES | XHTML_IDREF_ATTRIBUTES:
            if (
                fragment is None
                or origin not in body_nodes
                or (origin in moved_nodes) != (fragment_id(fragment, known) in moved)
            ):
                raise EPUBError(
                    "UNSUPPORTED_TARGET", "IDREF crosses the chapter split boundary"
                )
            return href
        if attribute == "css.id-selector":
            raise EPUBError(
                "UNSUPPORTED_TARGET",
                "Split requires explicit embedded selector analysis",
            )
        if fragment is not None:
            value = fragment_id(fragment, known)
            if source == resource and attribute == "css.url":
                raise EPUBError(
                    "UNSUPPORTED_TARGET",
                    "Split requires explicit CSS fragment analysis",
                )
            if value in moved:
                return relative_href(source, destination) + "#" + fragment
        if source == resource and not urlsplit(href).path:
            return relative_href(source, resource) + (
                "#" + fragment if fragment is not None else ""
            )
        return href

    return relocate


def rebase_chapter(package: Package, tree: Any, source: str, destination: str) -> None:
    if posixpath.dirname(source) == posixpath.dirname(destination):
        return

    def relocate(
        origin_source: str,
        attribute: str,
        href: str,
        target: str,
        fragment: str | None,
        origin: Any,
    ) -> str:
        if not urlsplit(href).path:
            return href
        return relative_href(destination, target) + (
            "#" + fragment if fragment is not None else ""
        )

    scan = ReferenceScan(
        package,
        reject_external=True,
        relocate=relocate,
        virtual_resources={destination},
    )
    scan.xml(source, tree)
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Cannot safely rebase chapter paths",
            {"issues": scan.issues},
        )


def merge_relocator(
    package_path: str,
    resource: str,
    following: str,
    known: set[str],
    boundary: str,
    ncx_resource: str | None,
) -> Callable[[str, str, str, str, str | None, Any], str]:
    def relocate(
        source: str,
        attribute: str,
        href: str,
        target: str,
        fragment: str | None,
        origin: Any,
    ) -> str:
        new_source = resource if source == following else source
        if target != following:
            if (
                source == following
                and posixpath.dirname(source) != posixpath.dirname(new_source)
                and urlsplit(href).path
            ):
                return relative_href(new_source, target) + (
                    "#" + fragment if fragment is not None else ""
                )
            return href
        if source == package_path and fragment is None:
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Package references require explicit migration"
            )
        if fragment is not None:
            fragment_id(fragment, known)
            if source == following and not urlsplit(href).path:
                return href
        else:
            if attribute != "href" and not (
                source == ncx_resource and attribute == "src"
            ):
                raise EPUBError(
                    "UNSUPPORTED_TARGET",
                    "Whole-document non-link reference cannot merge",
                )
            fragment = quote(boundary, safe="-._~")
        return relative_href(new_source, resource) + "#" + fragment

    return relocate


def move_split_navigation_children(
    primary: Any, item: Any, nav_resource: str, destination: str
) -> None:
    lists = primary.findall(XHTML + "ol")
    if len(lists) != 1 or lists[0].attrib:
        return
    ordered = lists[0]
    moved = []
    for child in reversed(list(ordered)):
        links = list(child.iter(XHTML + "a"))
        if not links:
            break
        if any(
            not link.get("href")
            or not urlsplit(link.get("href")).path
            or resolve_resource(nav_resource, urlsplit(link.get("href")).path)
            != destination
            for link in links
        ):
            break
        moved.append(child)
    if moved:
        nested = etree.SubElement(item, XHTML + "ol")
        for child in reversed(moved):
            nested.append(child)
        if not len(ordered):
            primary.remove(ordered)


def split_chapter(
    package: Package,
    operation: ChapterSplit,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
) -> Change:
    spine, ordered, nav_resource, nav_tree = flat_navigation(
        package,
        operation.expected_order,
        complex_navigation=operation.migrate_references,
    )
    scan = (
        None
        if operation.migrate_references
        else check_references(package, count_targets={operation.resource})
    )
    index, _, tree = plain_chapter(
        package,
        operation.resource,
        operation.expected_sha256,
        operation.expected_order,
        spine,
        scan,
    )
    if (
        not operation.destination.endswith(".xhtml")
        or not operation.title.strip()
        or (
            not operation.migrate_references
            and posixpath.dirname(operation.destination)
            != posixpath.dirname(operation.resource)
        )
    ):
        raise EPUBError(
            "INVALID_TARGET",
            "Split requires a new XHTML path and a title; default mode uses the same directory",
        )
    check_name(operation.destination)
    package.require_available_resource_path(operation.destination)
    body = tree.getroot().find(XHTML + "body")
    if operation.boundary >= len(body) or any(
        not isinstance(child.tag, str) or (child.tail or "").strip() for child in body
    ):
        raise EPUBError(
            "INVALID_BOUNDARY", "Split boundary must divide top-level body elements"
        )
    ncx_resource, ncx_tree, ncx_primary = (
        linked_ncx(package, operation.expected_order)
        if operation.migrate_references
        else (None, None, [])
    )
    if operation.migrate_references:
        ids = tree.getroot().xpath("//@id | //@xml:id")
        known = set(ids)
        if len(known) != len(ids):
            raise EPUBError("DUPLICATE_ID", "Split source has duplicate IDs")
        moved = {
            value
            for child in list(body)[operation.boundary :]
            for value in anchor_ids(child)
        }
        body_nodes = {node for child in body for node in child.iter()}
        moved_nodes = {
            node for child in list(body)[operation.boundary :] for node in child.iter()
        }
        trees = {operation.resource: tree, nav_resource: nav_tree}
        if ncx_resource is not None:
            trees[ncx_resource] = ncx_tree
        scan = check_references(
            package,
            relocate=split_relocator(
                operation.resource,
                operation.destination,
                known,
                moved,
                body_nodes,
                moved_nodes,
            ),
            xml_trees=trees,
            relocating_ids=moved,
        )
        overlay.update(scan.overlay)
    second = deepcopy(tree)
    second_body = second.getroot().find(XHTML + "body")
    for child in list(body)[operation.boundary :]:
        body.remove(child)
    for child in list(second_body)[: operation.boundary]:
        second_body.remove(child)
    if operation.migrate_references:
        rebase_chapter(package, second, operation.resource, operation.destination)
    titles = second.getroot().findall(f"{XHTML}head/{XHTML}title")
    if len(titles) != 1 or len(titles[0]):
        raise EPUBError("UNSUPPORTED_TARGET", "Expected one plain document title")
    titles[0].text = operation.title
    package.add_manifest_resource(
        operation.destination, operation.id, "application/xhtml+xml"
    )
    spine.insert(index + 1, etree.Element(OPF + "itemref", idref=operation.id))
    item = etree.Element(XHTML + "li")
    anchor = etree.SubElement(
        item, XHTML + "a", href=relative_href(nav_resource, operation.destination)
    )
    anchor.text = operation.title
    if operation.migrate_references:
        primary = ordered[index]
        move_split_navigation_children(
            primary, item, nav_resource, operation.destination
        )
        parent = primary.getparent()
        parent.insert(parent.index(primary) + 1, item)
    else:
        ordered.insert(index + 1, item)
    if ncx_resource is not None:
        split_ncx(ncx_tree, ncx_resource, ncx_primary[index], operation)
        sync_ncx_order(
            ncx_tree,
            ncx_resource,
            package,
            {operation.resource: tree, operation.destination: second},
        )
        overlay[ncx_resource] = xml_bytes(ncx_tree)
    overlay[operation.resource] = xml_bytes(tree)
    overlay[nav_resource] = xml_bytes(nav_tree)
    additions[operation.destination] = xml_bytes(second)
    return Change(
        field="chapter.split",
        before=operation.resource,
        after=operation.destination,
        resource=operation.resource,
    )


def head_signature(tree: Any) -> bytes:
    head = deepcopy(tree.getroot().find(XHTML + "head"))
    titles = head.findall(XHTML + "title")
    if len(titles) != 1 or len(titles[0]) or titles[0].attrib:
        raise EPUBError("UNSUPPORTED_TARGET", "Expected one plain document title")
    titles[0].text = ""
    return etree.tostring(head, method="c14n", with_comments=True)


def merge_chapters(
    package: Package,
    operation: ChapterMerge,
    overlay: dict[str, bytes],
    deletions: set[str],
) -> Change:
    spine, ordered, nav_resource, nav_tree = flat_navigation(
        package,
        operation.expected_order,
        complex_navigation=operation.migrate_references,
    )
    scan = (
        None
        if operation.migrate_references
        else check_references(
            package, count_targets={operation.resource, operation.following}
        )
    )
    index, _, first = plain_chapter(
        package,
        operation.resource,
        operation.expected_sha256,
        operation.expected_order,
        spine,
        scan,
    )
    following_index, node, second = plain_chapter(
        package,
        operation.following,
        operation.following_sha256,
        operation.expected_order,
        spine,
        scan,
    )
    if following_index != index + 1 or (
        not operation.migrate_references
        and posixpath.dirname(operation.resource)
        != posixpath.dirname(operation.following)
    ):
        raise EPUBError(
            "INVALID_TARGET",
            "Merge requires adjacent chapters; default mode uses the same directory",
        )
    root, other = first.getroot(), second.getroot()
    body, next_body = root.find(XHTML + "body"), other.find(XHTML + "body")
    if (
        root.attrib != other.attrib
        or body.attrib != next_body.attrib
        or (
            not operation.migrate_references
            and head_signature(first) != head_signature(second)
        )
        or any(
            not isinstance(child.tag, str) or (child.tail or "").strip()
            for child in [*body, *next_body]
        )
    ):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Chapter heads and body attributes must be compatible"
        )
    ids = root.xpath("//@id | //@xml:id") + other.xpath("//@id | //@xml:id")
    if len(ids) != len(set(ids)):
        raise EPUBError("DUPLICATE_ID", "Merged chapter would contain duplicate IDs")
    ncx_resource, ncx_tree, _ = (
        linked_ncx(package, operation.expected_order)
        if operation.migrate_references
        else (None, None, [])
    )
    if operation.migrate_references:
        boundary = next_body[0].get("id") if len(next_body) else None
        if not boundary:
            raise EPUBError(
                "UNSUPPORTED_TARGET",
                "Reference migration requires an existing ID on the following first block",
            )
        trees = {
            operation.resource: first,
            operation.following: second,
            nav_resource: nav_tree,
        }
        if ncx_resource is not None:
            trees[ncx_resource] = ncx_tree
        following_ids = anchor_ids(other)
        scan = check_references(
            package,
            relocate=merge_relocator(
                package.path,
                operation.resource,
                operation.following,
                following_ids,
                boundary,
                ncx_resource,
            ),
            xml_trees=trees,
            relocating_ids=following_ids,
        )
        overlay.update(
            {
                key: value
                for key, value in scan.overlay.items()
                if key != operation.following
            }
        )
    if operation.migrate_references and head_signature(first) != head_signature(second):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Chapter heads must match after URI relocation"
        )
    for child in list(next_body):
        body.append(child)
    node.getparent().remove(node)
    spine.remove(spine[following_index])
    if not operation.migrate_references:
        ordered.remove(ordered[following_index])
    package.dirty = True
    if ncx_resource is not None:
        sync_ncx_order(ncx_tree, ncx_resource, package, {operation.resource: first})
        overlay[ncx_resource] = xml_bytes(ncx_tree)
    overlay[operation.resource] = xml_bytes(first)
    overlay[nav_resource] = xml_bytes(nav_tree)
    deletions.add(operation.following)
    return Change(
        field="chapter.merge",
        before=operation.following,
        after=operation.resource,
        resource=operation.resource,
    )


def move_between(
    package: Package, operation: NodeMoveBetween, overlay: dict[str, bytes]
) -> Change:
    source, destination = operation.resource, operation.destination
    copying = operation.operation == "content.node_copy_between"
    if package.version != "3.0" or source == destination:
        raise EPUBError("INVALID_TARGET", "Transfer requires distinct EPUB 3 documents")
    navigation = navigation_resources(package)
    if source in navigation or destination in navigation:
        raise EPUBError("INVALID_TARGET", "Cannot transfer nodes to or from navigation")
    edits = ContentEdits(package)
    first, second = edits.document(source), edits.document(destination)
    node = locate_element(first, operation.path)
    parent = locate_element(second, operation.parent_path)
    if (
        not eligible(node)
        or not eligible(parent)
        or node.tag == XHTML + "body"
        or node_sha256(node) != operation.expected_sha256
        or node_sha256(parent) != operation.parent_sha256
    ):
        raise EPUBError(
            "STALE_TARGET",
            "Node or destination digest differs",
            {
                "actual": {
                    "expected_sha256": node_sha256(node),
                    "parent_sha256": node_sha256(parent),
                }
            },
        )
    if operation.position > len(parent):
        raise EPUBError("INVALID_NODE", "Invalid transfer position")
    moved_nodes = set(node.iter())
    if any(not eligible(child) for child in moved_nodes):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Transferred subtree contains unsupported markup"
        )
    moved = anchor_ids(node)
    known = anchor_ids(first.getroot())
    dest_ids = anchor_ids(second.getroot())
    if (
        len(known) != len(first.xpath("//@id | //@xml:id"))
        or len(dest_ids) != len(second.xpath("//@id | //@xml:id"))
        or moved & dest_ids
    ):
        raise EPUBError(
            "DUPLICATE_ID", "Transfer contains duplicate or conflicting IDs"
        )

    def relocate(
        resource: str,
        attribute: str,
        href: str,
        target: str,
        fragment: str | None,
        origin: Any,
    ) -> str:
        moving = resource == source and origin in moved_nodes
        if copying and not moving:
            return href
        new_source = destination if moving else resource
        new_target = target
        if target == source and fragment is not None:
            if attribute == "css.id-selector":
                if decode_fragment(fragment) in moved:
                    raise EPUBError(
                        "UNSUPPORTED_TARGET",
                        "Moved anchor has an embedded CSS selector",
                    )
                return href
            value = fragment_id(fragment, known)
            if value in moved:
                new_target = destination
        if (
            target == destination
            and fragment is not None
            and attribute != "css.id-selector"
        ):
            fragment_id(fragment, dest_ids)
        if attribute in ARIA_IDREF_ATTRIBUTES | XHTML_IDREF_ATTRIBUTES:
            if new_target != new_source:
                raise EPUBError(
                    "UNSUPPORTED_TARGET", "IDREF crosses the node move boundary"
                )
            return href
        if attribute == "css.id-selector":
            return href
        if attribute == "css.url" and not urlsplit(href).path:
            if new_target != new_source:
                raise EPUBError(
                    "UNSUPPORTED_TARGET", "Local CSS fragment crosses the move boundary"
                )
            return href
        if new_source == resource and new_target == target:
            return href
        if new_source == new_target and not urlsplit(href).path and fragment:
            return href
        return relative_href(new_source, new_target) + (
            "#" + fragment if fragment is not None else ""
        )

    trees = {source: first, destination: second}
    ncx = next((path for path, kind in navigation.items() if kind == "ncx"), None)
    if ncx is not None:
        trees[ncx] = read_navigation(edits, ncx, "ncx")
    scan = ReferenceScan(
        package,
        relocate=relocate,
        xml_trees=trees,
        reject_external=True,
        relocating_ids=moved,
    )
    scan.run()
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Cannot safely transfer node with unresolved references",
            {"issues": scan.issues},
        )
    if copying:
        node = deepcopy(node)
        node.tail = None
        parent.insert(operation.position, node)
        edits.dirty.add(destination)
        edits.flush(overlay)
        return Change(
            field=operation.operation,
            before=operation.expected_sha256,
            after=node_sha256(node),
            resource=destination,
            path=element_path(node),
        )
    detach_node(node)
    parent.insert(operation.position, node)
    if ncx is not None and ncx in scan.overlay:
        sync_ncx_order(trees[ncx], ncx, package, trees)
        overlay[ncx] = xml_bytes(trees[ncx])
    overlay.update({key: value for key, value in scan.overlay.items() if key != ncx})
    edits.dirty.update({source, destination})
    edits.flush(overlay)
    return Change(
        field=operation.operation,
        before=operation.expected_sha256,
        after=node_sha256(node),
        resource=destination,
        path=element_path(node),
    )
