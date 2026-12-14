import hashlib
import posixpath
from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from epubkit import models
from epubkit.book import package as opf
from epubkit.book.archive import MAX_XML_BYTES, check_name, member_digest, read_input, read_xml
from epubkit.book.package import OPF, Package, etree
from epubkit.book.paths import decode_fragment, relative_href, resolve_resource
from epubkit.models import Change, EPUBError
from epubkit.models.base import reject_if, require_target_digest
from epubkit.models.edit import ChapterEdit, ChapterStructure
from epubkit.tools import navigation as navdoc
from epubkit.tools.content import document as xhtml
from epubkit.tools.content.document import XHTML, ContentEdits
from epubkit.tools.content.importer import import_chapter
from epubkit.tools.navigation import NCX
from epubkit.tools.resources import references

XML_ID = "{http://www.w3.org/XML/1998/namespace}id"


@dataclass(slots=True)
class ChapterNavigation:
    spine: Any
    items: Any
    resource: str
    tree: Any
    root: Any
    ncx: str | None
    paths: list[str | None]
    order: list[str]
    migrate: bool
    manifest: dict[str, Any]
    inventory: list[models.ResourceInfo] | None = None

    def check_incoming(self, package: Package, chapters: dict[str, Any]) -> None:
        scan = references.ReferenceScan(
            package,
            inventory=self.inventory,
            count_targets=set(chapters),
            xml_trees=self.trees(None, chapters),
        ).checked()
        if any(count != 2 for count in scan.counts.values()):
            raise EPUBError("REFERENCED_CHAPTER", "Chapter has additional incoming references")

    def write(
        self, package: Package, overlay: dict[str, bytes], ncx_tree: Any, chapters: dict[str, Any]
    ) -> None:
        if self.ncx is not None:
            sync_ncx_order(ncx_tree, self.ncx, package, chapters)
            overlay[self.ncx] = opf.xml_bytes(ncx_tree)
        overlay[self.resource] = opf.xml_bytes(self.tree)

    def trees(self, ncx_tree: Any, chapters: dict[str, Any]) -> dict[str, Any]:
        trees = {self.resource: self.tree, **chapters}
        if self.ncx is not None and ncx_tree is not None:
            trees[self.ncx] = ncx_tree
        return trees


def chapter_navigation(package: Package, op: ChapterEdit) -> ChapterNavigation:
    expected = op.expected_order
    migrate = isinstance(op, ChapterStructure) and op.migrate_references
    digest = None if isinstance(op, ChapterStructure) else op.navigation_sha256
    complex_navigation = migrate or digest is not None
    if package.version != "3.0":
        raise EPUBError("UNSUPPORTED_VERSION", "Chapter structure edits require EPUB 3")
    spine = package.spine_node()
    manifest = package.manifest_items()
    order = package.reading_order(manifest)
    if [entry.idref for entry in order] != expected:
        raise EPUBError("STALE_TARGET", "Spine order differs from expectation")
    if len(set(expected)) != len(expected) or any(not e.linear or e.properties for e in order):
        raise EPUBError(
            "UNSUPPORTED_SPINE", "Expected unique linear spine entries without properties"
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
    navs = navdoc.navigation_resources(package, manifest)
    reject_if(len(navs) != 1 and not migrate, "UNSUPPORTED_NAVIGATION", "Expected only EPUB 3 NAV")
    resource = next(path for path, kind in navs.items() if kind == "nav")
    tree = ContentEdits(package).document(resource)
    ordered = navdoc.section_list(tree, "toc", chapter=True)
    if digest is not None and tree.getroot().find(XHTML + "body") not in ordered.iterancestors():
        raise EPUBError("INVALID_NAVIGATION", "Expected one toc nav")
    if digest is not None and (actual := xhtml.node_sha256(ordered)) != digest:
        raise EPUBError(
            "STALE_TARGET", "TOC digest differs", {"actual": {"navigation_sha256": actual}}
        )
    resources = [entry.resource for entry in order]
    ncx = next((path for path, kind in navs.items() if kind == "ncx"), None)
    nav = ChapterNavigation(
        spine, ordered, resource, tree, ordered, ncx, resources, expected, migrate, manifest
    )
    if complex_navigation:
        links = ((node, node.get("href")) for node in ordered.iter(XHTML + "a"))
        nav.items = primary_items(links, resource, resources)
        return nav
    if len(ordered) != len(order) or (ordered.text or "").strip():
        raise EPUBError("UNSUPPORTED_NAVIGATION", "TOC and Spine must correspond one-to-one")
    for item, entry in zip(ordered, order, strict=True):
        plain = item.tag == XHTML + "li" and not item.attrib and len(item) == 1
        if not plain or (item.text or "").strip() or (item.tail or "").strip():
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Complex TOC item")
        anchor = item[0]
        reject_if(
            anchor.tag != XHTML + "a"
            or set(anchor.attrib) != {"href"}
            or len(anchor)
            or (anchor.tail or "").strip()
            or resolve_resource(resource, anchor.get("href")) != entry.resource
            or entry.resource == resource,
            "UNSUPPORTED_NAVIGATION",
            "Expected simple chapter links in Spine order",
        )
    return nav


def primary_items(
    links: Iterable[tuple[Any, str | None]],
    resource: str,
    resources: list[str | None],
    *,
    ncx: bool = False,
) -> list[Any]:
    paths = set(resources)
    primary = []
    targets = []
    for label, href in links:
        if not href:
            continue
        parsed = urlsplit(href)
        if parsed.scheme or parsed.netloc or parsed.query or not parsed.path:
            reject_if(ncx, "UNSUPPORTED_NAVIGATION", "Unsupported NCX target URI")
            continue
        if parsed.fragment and not ncx:
            continue
        target = resolve_resource(resource, parsed.path)
        if parsed.fragment or target not in paths:
            continue
        item = label.getparent()
        if ncx:
            item = item.getparent()
        elif item.tag != XHTML + "li" or len(item.findall(XHTML + "a")) != 1:
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Ambiguous primary TOC item")
        primary.append(item)
        targets.append(target)
    if targets != resources or resource in paths:
        raise EPUBError(
            "UNSUPPORTED_NAVIGATION", "Primary navigation entries must match Spine order"
        )
    return primary


def linked_ncx(
    package: Package, resource: str | None, resources: list[str | None]
) -> tuple[Any, list[Any]]:
    if resource is None:
        return None, []
    tree = navdoc.read_navigation(ContentEdits(package), resource, "ncx")
    links = ((label, href) for label, href, _ in navdoc.ncx_nodes(tree))
    primary = primary_items(links, resource, resources, ncx=True)
    points = ncx_targets(tree)
    orders = [point.get("playOrder") for point in points]
    for point in points:
        contents = point.findall(NCX + "content")
        if len(contents) != 1 or not contents[0].get("src"):
            raise EPUBError("UNSUPPORTED_NAVIGATION", "Ambiguous NCX target")
    if any(value is not None for value in orders) and any(
        not (value or "").isdigit() or int(value) < 1 for value in orders
    ):
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Inconsistent NCX playOrder")
    return tree, primary


def ncx_targets(tree: Any) -> list[Any]:
    return list(tree.iter(NCX + "navPoint", NCX + "pageTarget", NCX + "navTarget"))


def sync_ncx_order(tree: Any, resource: str, package: Package, chapters: dict[str, Any]) -> None:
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
            reject_if(target not in order, "UNSUPPORTED_NAVIGATION", "NCX target is outside Spine")
            try:
                fragment = decode_fragment(parsed.fragment)
            except ValueError as exc:
                raise EPUBError("UNSUPPORTED_NAVIGATION", "Invalid NCX fragment encoding") from exc
            position = -1
            if fragment:
                if target not in positions:
                    document = chapters.get(target)
                    if document is None:
                        document = xhtml.read_document(package, target)
                    anchors = positions[target] = {}
                    for index, node in enumerate(document.iter("*")):
                        for value in (node.get("id"), node.get(XML_ID)):
                            if value is None:
                                continue
                            reject_if(value in anchors, "DUPLICATE_ID", "Ambiguous NCX anchor")
                            anchors[value] = index
                if fragment not in positions[target]:
                    raise EPUBError("UNSUPPORTED_NAVIGATION", "Unresolved NCX fragment")
                position = positions[target][fragment]
            targets.append((order[target], position))
        ranks = {key: index + 1 for index, key in enumerate(sorted(set(targets)))}
        for point, key in zip(points, targets, strict=True):
            point.set("playOrder", str(ranks[key]))
    depths = [1 + len(list(n.iterancestors(NCX + "navPoint"))) for n in root.iter(NCX + "navPoint")]
    metadata = root.xpath("./ncx:head/ncx:meta[@name='dtb:depth']", namespaces={"ncx": NCX[1:-1]})
    for node in metadata:
        node.set("content", str(max(depths, default=0)))


def links_to(links: list[Any], source: str, target: str, attribute: str = "href") -> bool:
    for link in links:
        path = urlsplit(link.get(attribute) or "").path
        if not path or resolve_resource(source, path) != target:
            return False
    return bool(links)


def split_ncx(tree: Any, resource: str, primary: Any, op: models.ChapterSplit) -> None:
    ids = set(tree.xpath("//@id | //@xml:id"))
    reject_if(op.id in ids, "DUPLICATE_ID", "Split NCX ID already exists")
    point = etree.Element(NCX + "navPoint", id=op.id)
    label = etree.SubElement(point, NCX + "navLabel")
    etree.SubElement(label, NCX + "text").text = op.title
    etree.SubElement(point, NCX + "content", src=relative_href(resource, op.destination))
    moved = []
    for child in reversed(primary.findall(NCX + "navPoint")):
        contents = list(child.iter(NCX + "content"))
        if not links_to(contents, resource, op.destination, "src"):
            break
        moved.append(child)
    point.extend(reversed(moved))
    primary.addnext(point)


def add_chapter(
    package: Package,
    op: models.ChapterAdd,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
    inputs: list[tuple[Path, str]],
) -> Change:
    nav = chapter_navigation(package, op)
    references.check_references(package, xml_trees={nav.resource: nav.tree})
    if op.position > len(nav.spine) or not op.resource.endswith(".xhtml"):
        raise EPUBError("INVALID_TARGET", "Invalid chapter position or extension")
    package.require_available_resource_path(op.resource)
    if not op.title.strip() or not op.language.strip():
        raise EPUBError("INVALID_METADATA", "Chapter title and language must not be blank")
    source, data = read_input(op.source, op.sha256, MAX_XML_BYTES, "Chapter")
    imported = import_chapter(op, data, op.language)
    package.add_manifest_resource(op.resource, op.id, "application/xhtml+xml")
    nav.spine.insert(op.position, etree.Element(OPF + "itemref", idref=op.id))
    item = navdoc.nav_item(relative_href(nav.resource, op.resource), op.title)
    if op.navigation_sha256 is None:
        nav.items.insert(op.position, item)
    elif op.position < len(nav.items):
        nav.items[op.position].addprevious(item)
    else:
        nav.items[-1].addnext(item)
    overlay[nav.resource] = opf.xml_bytes(nav.tree)
    additions[op.resource] = imported
    inputs.append((source, op.sha256))
    return Change.at("chapter.add", op.resource, None, op.title)


def remove_chapter(
    package: Package, op: models.ChapterRemove, overlay: dict[str, bytes], deletions: set[str]
) -> Change:
    nav = chapter_navigation(package, op)
    reject_if(len(nav.spine) <= 1, "REQUIRED_CHAPTER", "Cannot remove the last chapter")
    index, node = chapter_target(package, nav, op.resource)
    require_target_digest(
        member_digest(package.archive, op.resource),
        op.expected_sha256,
        "Chapter digest differs from expectation",
    )
    item = nav.items[index]
    anchor = item.find(XHTML + "a")
    if anchor is None:
        raise EPUBError("INVALID_NAVIGATION", "Expected a primary chapter link")
    if "".join(anchor.itertext()) != op.expected_label:
        raise EPUBError("STALE_TARGET", "Chapter label differs from expectation")
    incoming = references.incoming_references(
        package, op.resource, xml_trees={nav.resource: nav.tree}
    )
    links = list(item.iter(XHTML + "a"))
    if not links_to(links, nav.resource, op.resource) or incoming.total != len(links) + 1:
        raise EPUBError(
            "REFERENCED_CHAPTER", "Chapter has additional incoming references or nested chapters"
        )
    if op.navigation_sha256 is None:
        expected = {
            (package.path, "href", node.get("href")),
            (nav.resource, "href", anchor.get("href")),
        }
        if {(ref.source, ref.attribute, ref.href) for ref in incoming.references} != expected:
            raise EPUBError("REFERENCED_CHAPTER", "Chapter has additional incoming references")
    node.getparent().remove(node)
    nav.spine.remove(nav.spine[index])
    parent = item.getparent()
    opf.detach_node(item)
    navdoc.prune_list(parent, nav.root, chapter=True)
    package.dirty = True
    overlay[nav.resource] = opf.xml_bytes(nav.tree)
    deletions.add(op.resource)
    return Change.at("chapter.remove", op.resource, op.expected_label, None)


def chapter_target(package: Package, nav: ChapterNavigation, resource: str) -> tuple[int, Any]:
    if nav.inventory is None:
        nav.inventory = package.resources(nav.manifest)
        nav.manifest = {key: nav.manifest[key] for key in nav.order}
    item = package.require_resource(
        resource,
        "Expected one declared Spine chapter",
        {"application/xhtml+xml"},
        inventory=nav.inventory,
    )
    identifier = item.id
    reject_if(identifier not in nav.order, "INVALID_TARGET", "Expected one declared Spine chapter")
    index = nav.order.index(identifier)
    node = nav.manifest[identifier]
    if not opf.ordinary_manifest_item(node):
        raise EPUBError("UNSUPPORTED_TARGET", "Chapter has additional manifest semantics")
    if identifier in opf.package_id_references(
        package, excluding=(node, nav.spine[index]), include_ids=True
    ):
        raise EPUBError("REFERENCED_CHAPTER", "Chapter manifest ID has another package reference")
    return index, node


def plain_chapter(
    package: Package,
    nav: ChapterNavigation,
    resource: str,
    digest: str,
    *,
    field: str = "expected_sha256",
) -> tuple[int, Any, Any, bool]:
    index, node = chapter_target(package, nav, resource)
    try:
        data = read_xml(package.archive, resource)
        require_target_digest(
            hashlib.sha256(data).hexdigest(),
            digest,
            "Chapter digest differs from expectation",
            field=field,
        )
        tree = xhtml.parse_document(data)
    except EPUBError as exc:
        exc.details = {"resource": resource, **(exc.details or {})}
        raise
    root = tree.getroot()
    head = root.find(XHTML + "head")
    body = root.find(XHTML + "body")
    if (
        (tree.docinfo.doctype and not nav.migrate)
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
        raise EPUBError("UNSUPPORTED_TARGET", "Expected simple XHTML head and block-only body")
    return index, node, tree, simple_doctype(data) if tree.docinfo.doctype else False


def anchor_ids(node: Any) -> set[str]:
    return set(
        node.xpath("descendant-or-self::*/@id | descendant-or-self::*/@xml:id", smart_strings=False)
    )


def block_children(body: Any) -> bool:
    return all(isinstance(child.tag, str) and not (child.tail or "").strip() for child in body)


def fragment_id(fragment: str, known: set[str]) -> str:
    try:
        value = decode_fragment(fragment)
    except ValueError as exc:
        raise EPUBError("UNSUPPORTED_URI", "Invalid chapter fragment encoding") from exc
    if value not in known or value.startswith("epubcfi("):
        raise EPUBError("UNSUPPORTED_URI", "Unresolved or unsupported chapter fragment")
    return value


def split_relocator(
    op: models.ChapterSplit, known: set[str], moved: set[str], body: Any
) -> references.Relocator:
    resource = op.resource
    moved_blocks = None

    def relocate(
        source: str, attribute: str, href: str, target: str, fragment: str | None, origin: Any
    ) -> str:
        nonlocal moved_blocks
        if target != resource:
            return href
        if attribute in references.IDREF_ATTRIBUTES:
            if moved_blocks is None:
                moved_blocks = set(body[op.boundary :])
            block = origin
            while block is not None and block.getparent() is not body:
                block = block.getparent()
            if (
                fragment is None
                or block is None
                or (block in moved_blocks) != (fragment_id(fragment, known) in moved)
            ):
                raise EPUBError("UNSUPPORTED_TARGET", "IDREF crosses the chapter split boundary")
            return href
        if attribute == "css.id-selector":
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Split requires explicit embedded selector analysis"
            )
        if fragment is not None:
            value = fragment_id(fragment, known)
            if source == resource and attribute == "css.url":
                raise EPUBError(
                    "UNSUPPORTED_TARGET", "Split requires explicit CSS fragment analysis"
                )
            if value in moved:
                return relative_href(source, op.destination, fragment)
        if source == resource and not urlsplit(href).path:
            return relative_href(source, resource, fragment)
        return href

    return relocate


def cross_directory(source: str, destination: str) -> bool:
    return posixpath.dirname(source) != posixpath.dirname(destination)


def rebase_href(destination: str, href: str, target: str, fragment: str | None) -> str:
    return relative_href(destination, target, fragment) if urlsplit(href).path else href


def rebase_chapter(package: Package, tree: Any, source: str, destination: str) -> None:
    if not cross_directory(source, destination):
        return

    scan = references.ReferenceScan(
        package,
        virtual_resources={destination},
        rewrite=lambda _, attr, href, target, fragment, node: rebase_href(
            destination, href, target, fragment
        ),
    )
    scan.xml(source, tree)
    scan.require_complete("Cannot safely rebase chapter paths")


def merge_relocator(
    package_path: str,
    op: models.ChapterMerge,
    known: set[str],
    boundary: str,
    ncx_resource: str | None,
) -> references.Relocator:
    resource, following = op.resource, op.following
    rebase = cross_directory(following, resource)

    def relocate(
        source: str, attribute: str, href: str, target: str, fragment: str | None, origin: Any
    ) -> str:
        new_source = resource if source == following else source
        if target != following:
            if source == following and rebase:
                return rebase_href(new_source, href, target, fragment)
            return href
        if source == package_path and fragment is None:
            raise EPUBError("UNSUPPORTED_TARGET", "Package references require explicit migration")
        if fragment is not None:
            fragment_id(fragment, known)
            if source == following and not urlsplit(href).path:
                return href
        else:
            if attribute != "href" and not (source == ncx_resource and attribute == "src"):
                raise EPUBError(
                    "UNSUPPORTED_TARGET", "Whole-document non-link reference cannot merge"
                )
            fragment = quote(boundary, safe="-._~")
        return relative_href(new_source, resource, fragment)

    return relocate


def move_split_navigation_children(
    primary: Any, item: Any, nav_resource: str, destination: str
) -> None:
    lists = primary.findall(XHTML + "ol")
    if len(lists) != 1 or lists[0].attrib:
        return
    ordered = lists[0]
    moved = []
    for child in reversed(ordered):
        links = list(child.iter(XHTML + "a"))
        if not links_to(links, nav_resource, destination):
            break
        moved.append(child)
    if moved:
        nested = etree.SubElement(item, XHTML + "ol")
        nested.extend(reversed(moved))
        if not len(ordered):
            primary.remove(ordered)


def simple_doctype(data: bytes) -> bool:
    return data.count(b"<!DOCTYPE") == 1 and b"<!DOCTYPE html>" in data


def split_body(tree: Any, body: Any, boundary: int, simple: bool) -> Any:
    root = tree.getroot()
    if tree.docinfo.doctype and not simple:
        root.remove(body)
        try:
            html = deepcopy(tree).getroot()
        finally:
            root.append(body)
    else:
        html = etree.Element(root.tag, attrib=root.attrib, nsmap=root.nsmap)
        if simple:
            html.getroottree().docinfo.public_id = None
        html.text = root.text
        html.append(deepcopy(root[0]))
    target = etree.SubElement(html, body.tag, attrib=body.attrib, nsmap=body.nsmap)
    target.text, target.tail = body.text, body.tail
    child = body[boundary]
    while child is not None:
        following = child.getnext()
        target.append(child)
        child = following
    return html.getroottree()


def split_chapter(
    package: Package,
    op: models.ChapterSplit,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
) -> Change:
    nav = chapter_navigation(package, op)
    index, _, tree, simple = plain_chapter(package, nav, op.resource, op.expected_sha256)
    reject_if(
        not op.destination.endswith(".xhtml")
        or not op.title.strip()
        or (not op.migrate_references and cross_directory(op.destination, op.resource)),
        "INVALID_TARGET",
        "Split requires a new XHTML path and a title; default mode uses the same directory",
    )
    check_name(op.destination)
    package.require_available_resource_path(op.destination)
    body = tree.getroot().find(XHTML + "body")
    if op.boundary >= len(body) or not block_children(body):
        raise EPUBError("INVALID_BOUNDARY", "Split boundary must divide top-level body elements")
    ncx_tree, ncx_primary = linked_ncx(package, nav.ncx, nav.paths)
    if op.migrate_references:
        known = xhtml.unique_ids(tree, "Split source has duplicate IDs")
        moved = set(
            body.xpath(
                "./*[position() > $boundary]/descendant-or-self::*/@*[name()='id' or name()='xml:id']",
                boundary=op.boundary,
                smart_strings=False,
            )
        )
        trees = nav.trees(ncx_tree, {op.resource: tree})
        relocate = split_relocator(op, known, moved, body)
        references.relocate_references(
            package, trees, relocate, moved, overlay, inventory=nav.inventory
        )
    else:
        nav.check_incoming(package, {op.resource: tree})
    second = split_body(tree, body, op.boundary, simple)
    rebase_chapter(package, second, op.resource, op.destination)
    titles = second.getroot().findall(f"{XHTML}head/{XHTML}title")
    if len(titles) != 1 or len(titles[0]):
        raise EPUBError("UNSUPPORTED_TARGET", "Expected one plain document title")
    titles[0].text = op.title
    package.add_manifest_resource(op.destination, op.id, "application/xhtml+xml")
    nav.spine.insert(index + 1, etree.Element(OPF + "itemref", idref=op.id))
    item = navdoc.nav_item(relative_href(nav.resource, op.destination), op.title)
    if op.migrate_references:
        move_split_navigation_children(nav.items[index], item, nav.resource, op.destination)
    nav.items[index].addnext(item)
    if nav.ncx is not None:
        split_ncx(ncx_tree, nav.ncx, ncx_primary[index], op)
    nav.write(package, overlay, ncx_tree, {op.resource: tree, op.destination: second})
    overlay[op.resource] = opf.xml_bytes(tree)
    additions[op.destination] = opf.xml_bytes(second)
    return Change.at("chapter.split", op.resource, op.resource, op.destination)


def head_signature(tree: Any) -> bytes:
    head = deepcopy(tree.getroot().find(XHTML + "head"))
    titles = head.findall(XHTML + "title")
    if len(titles) != 1 or len(titles[0]) or titles[0].attrib:
        raise EPUBError("UNSUPPORTED_TARGET", "Expected one plain document title")
    titles[0].text = ""
    return etree.tostring(head, method="c14n", with_comments=True)


def merge_chapters(
    package: Package, op: models.ChapterMerge, overlay: dict[str, bytes], deletions: set[str]
) -> Change:
    nav = chapter_navigation(package, op)
    index, _, first, _ = plain_chapter(package, nav, op.resource, op.expected_sha256)
    following_index, node, second, _ = plain_chapter(
        package, nav, op.following, op.following_sha256, field="following_sha256"
    )
    if following_index != index + 1 or (
        not op.migrate_references and cross_directory(op.resource, op.following)
    ):
        raise EPUBError(
            "INVALID_TARGET",
            "Merge requires adjacent chapters; default mode uses the same directory",
        )
    root, other = first.getroot(), second.getroot()
    body, next_body = root.find(XHTML + "body"), other.find(XHTML + "body")
    reject_if(
        root.attrib != other.attrib
        or body.attrib != next_body.attrib
        or not block_children(body)
        or not block_children(next_body),
        "UNSUPPORTED_TARGET",
        "Chapter heads and body attributes must be compatible",
    )
    conflict = "Merged chapter would contain duplicate IDs"
    following_ids = xhtml.unique_ids(second, conflict)
    reject_if(
        not xhtml.unique_ids(first, conflict).isdisjoint(following_ids), "DUPLICATE_ID", conflict
    )
    ncx_tree, _ = linked_ncx(package, nav.ncx, nav.paths)
    if op.migrate_references:
        boundary = next_body[0].get("id") if len(next_body) else None
        if not boundary:
            raise EPUBError(
                "UNSUPPORTED_TARGET",
                "Reference migration requires an existing ID on the following first block",
            )
        trees = nav.trees(ncx_tree, {op.resource: first, op.following: second})
        relocate = merge_relocator(package.path, op, following_ids, boundary, nav.ncx)
        references.relocate_references(
            package, trees, relocate, following_ids, overlay, inventory=nav.inventory
        )
    else:
        nav.check_incoming(package, {op.resource: first, op.following: second})
    if head_signature(first) != head_signature(second):
        raise EPUBError("UNSUPPORTED_TARGET", "Chapter heads must match after URI relocation")
    body.extend(list(next_body))
    node.getparent().remove(node)
    nav.spine.remove(nav.spine[following_index])
    if not op.migrate_references:
        nav.items.remove(nav.items[following_index])
    package.dirty = True
    nav.write(package, overlay, ncx_tree, {op.resource: first})
    overlay[op.resource] = opf.xml_bytes(first)
    deletions.add(op.following)
    return Change.at("chapter.merge", op.resource, op.following, op.resource)


def move_between(package: Package, op: models.NodeMoveBetween, overlay: dict[str, bytes]) -> Change:
    source, destination = op.resource, op.destination
    copying = op.operation == "content.node_copy_between"
    if package.version != "3.0" or source == destination:
        raise EPUBError("INVALID_TARGET", "Transfer requires distinct EPUB 3 documents")
    navigation = navdoc.navigation_resources(package)
    if source in navigation or destination in navigation:
        raise EPUBError("INVALID_TARGET", "Cannot transfer nodes to or from navigation")
    edits = ContentEdits(package)
    first, second = edits.document(source), edits.document(destination)
    node, parent = xhtml.transfer_nodes(first, second, op)
    if any(not xhtml.eligible(child) for child in node.iter()):
        raise EPUBError("UNSUPPORTED_TARGET", "Transferred subtree contains unsupported markup")
    moved = anchor_ids(node)
    conflict = "Transfer contains duplicate or conflicting IDs"
    known, dest_ids = xhtml.unique_ids(first, conflict), xhtml.unique_ids(second, conflict)
    reject_if(not moved.isdisjoint(dest_ids), "DUPLICATE_ID", conflict)

    def relocate(
        resource: str, attribute: str, href: str, target: str, fragment: str | None, origin: Any
    ) -> str:
        moving = (
            resource == source
            and origin is not None
            and (origin is node or node in origin.iterancestors())
        )
        if copying and not moving:
            return href
        new_source = destination if moving else resource
        new_target = target
        if target == source and fragment is not None:
            if attribute == "css.id-selector":
                if decode_fragment(fragment) in moved:
                    raise EPUBError(
                        "UNSUPPORTED_TARGET", "Moved anchor has an embedded CSS selector"
                    )
                return href
            value = fragment_id(fragment, known)
            if value in moved:
                new_target = destination
        if target == destination and fragment is not None and attribute != "css.id-selector":
            fragment_id(fragment, dest_ids)
        if attribute in references.IDREF_ATTRIBUTES:
            if new_target != new_source:
                raise EPUBError("UNSUPPORTED_TARGET", "IDREF crosses the node move boundary")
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
        return relative_href(new_source, new_target, fragment)

    trees = {source: first, destination: second}
    ncx = next((path for path, kind in navigation.items() if kind == "ncx"), None)
    if ncx is not None:
        trees[ncx] = navdoc.read_navigation(edits, ncx, "ncx")
    changes = references.relocate_references(package, trees, relocate, moved, overlay)
    if copying:
        node = deepcopy(node)
        node.tail = None
    else:
        opf.detach_node(node)
    parent.insert(op.position, node)
    if not copying:
        if ncx is not None and ncx in changes:
            sync_ncx_order(trees[ncx], ncx, package, trees)
            overlay[ncx] = opf.xml_bytes(trees[ncx])
        edits.dirty.add(source)
    edits.dirty.add(destination)
    edits.flush(overlay)
    return Change.at(
        op.operation,
        destination,
        op.expected_sha256,
        xhtml.node_sha256(node),
        path=xhtml.element_path(node),
    )
