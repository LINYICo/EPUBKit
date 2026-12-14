from collections.abc import Iterator
from typing import Any, Literal
from urllib.parse import urlsplit

from epubkit import models
from epubkit.book.archive import read_xml
from epubkit.book.package import Package, detach_node, etree, parse_xml
from epubkit.book.paths import UNSAFE_HREF, decode_fragment, resolve_resource
from epubkit.models import Change, EPUBError, QueryRequest, QueryResult
from epubkit.models.base import reject_if, require_target_digest
from epubkit.models.query import page_items
from epubkit.tools.content.document import XHTML, ContentEdits, element_path, node_sha256

NCX = "{http://www.daisy.org/z3986/2005/ncx/}"
EPUB_TYPE = "{http://www.idpf.org/2007/ops}type"
NavFormat = Literal["nav", "ncx"]
NavSection = Literal["toc", "landmarks", "page-list"]
NAV_SECTIONS: tuple[NavSection, ...] = ("toc", "landmarks", "page-list")


def navigation_resources(
    package: Package, items: dict[str, Any] | None = None
) -> dict[str, NavFormat]:
    if items is None:
        items = package.manifest_items()
    navs = [item for item in items.values() if "nav" in item.get("properties", "").split()]
    result: dict[str, NavFormat] = {}
    if package.version == "3.0":
        if len(navs) != 1 or navs[0].get("media-type") != "application/xhtml+xml":
            raise EPUBError("INVALID_NAVIGATION", "Expected one EPUB 3 navigation document")
        result[package.manifest_resource(navs[0])] = "nav"
    toc = package.spine_node().get("toc")
    if toc:
        if toc not in items or items[toc].get("media-type") != "application/x-dtbncx+xml":
            raise EPUBError("INVALID_NAVIGATION", "Invalid NCX spine reference")
        resource = package.manifest_resource(items[toc])
        reject_if(resource in result, "INVALID_NAVIGATION", "Conflicting navigation resources")
        result[resource] = "ncx"
    elif package.version == "2.0":
        raise EPUBError("INVALID_NAVIGATION", "EPUB 2 spine has no NCX reference")
    return result


def read_ncx(package: Package, resource: str) -> Any:
    tree = parse_xml(read_xml(package.archive, resource), ncx=True)
    reject_if(tree.getroot().tag != NCX + "ncx", "INVALID_NAVIGATION", "Invalid NCX root")
    return tree


def read_navigation(edits: ContentEdits, resource: str, format: NavFormat) -> Any:
    if format == "nav":
        return edits.document(resource)
    if resource not in edits.trees:
        edits.trees[resource] = read_ncx(edits.package, resource)
    return edits.trees[resource]


def section_list(tree: Any, section: NavSection, *, chapter: bool = False) -> Any:
    scope = tree if chapter else tree.getroot().find(XHTML + "body")
    code = "UNSUPPORTED_NAVIGATION" if chapter else "INVALID_NAVIGATION"
    tocs = [n for n in scope.iter(XHTML + "nav") if section in n.get(EPUB_TYPE, "").split()]
    if not tocs and section != "toc":
        return None
    reject_if(len(tocs) != 1, code, f"Expected one {section} nav")
    lists = tocs[0].findall(XHTML + "ol")
    reject_if(len(lists) != 1, code, "Expected one top-level toc list")
    return lists[0]


def prune_list(ordered: Any, root: Any, *, chapter: bool = False) -> None:
    if ordered is root or ordered.findall(XHTML + "li"):
        return
    if len(ordered) or ordered.attrib or (ordered.text or "").strip():
        code = "UNSUPPORTED_NAVIGATION" if chapter else "UNSUPPORTED_TARGET"
        raise EPUBError(code, "Cannot discard nonempty list metadata")
    if chapter and ordered.getparent().find(XHTML + "span") is not None:
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Cannot leave an empty TOC group")
    detach_node(ordered)


def nav_item(href: str, title: str) -> Any:
    item = etree.Element(XHTML + "li")
    etree.SubElement(item, XHTML + "a", href=href).text = title
    return item


def nav_nodes(ordered: Any, depth: int = 0) -> Iterator[tuple[Any, str | None, int]]:
    if ordered is None:
        return
    for item in ordered.findall(XHTML + "li"):
        labels = [child for child in item if child.tag in (XHTML + "a", XHTML + "span")]
        nested = item.findall(XHTML + "ol")
        if len(labels) != 1 or len(nested) > 1:
            raise EPUBError("INVALID_NAVIGATION", "Ambiguous toc list item")
        label = labels[0]
        href = label.get("href") if label.tag == XHTML + "a" else None
        reject_if(label.tag == XHTML + "a" and not href, "INVALID_NAVIGATION", "Missing toc href")
        yield label, href, depth
        if nested:
            yield from nav_nodes(nested[0], depth + 1)


def ncx_nodes(tree: Any) -> Iterator[tuple[Any, str | None, int]]:
    maps = tree.getroot().findall(NCX + "navMap")
    reject_if(len(maps) != 1, "INVALID_NAVIGATION", "Expected one NCX navMap")

    def walk(parent: Any, depth: int) -> Iterator[tuple[Any, str | None, int]]:
        for point in parent.findall(NCX + "navPoint"):
            labels = point.findall(f"{NCX}navLabel/{NCX}text")
            contents = point.findall(NCX + "content")
            if len(labels) != 1 or len(contents) != 1 or not contents[0].get("src"):
                raise EPUBError("INVALID_NAVIGATION", "Ambiguous NCX navigation point")
            yield labels[0], contents[0].get("src"), depth
            yield from walk(point, depth + 1)

    yield from walk(maps[0], 0)


def entries(
    edits: ContentEdits,
    resource: str,
    format: NavFormat,
    section: Literal["toc", "landmarks", "page-list", "all"] = "toc",
) -> Iterator[tuple[models.NavigationEntry, Any]]:
    tree = read_navigation(edits, resource, format)
    for part in NAV_SECTIONS if section == "all" else (section,):
        if format == "ncx" and part != "toc":
            continue
        root = section_list(tree, part) if format == "nav" else None
        checksum = node_sha256(root) if root is not None else None
        nodes = nav_nodes(root) if format == "nav" else ncx_nodes(tree)
        for node, href, depth in nodes:
            yield (
                models.NavigationEntry(
                    resource=resource,
                    format=format,
                    section=part,
                    path=element_path(node),
                    depth=depth,
                    label="".join(node.itertext()),
                    href=href,
                    editable=len(node) == 0,
                    section_sha256=checksum,
                ),
                node,
            )


class NavigationReader:
    def __init__(self, package: Package):
        self.navs = navigation_resources(package)
        self.package = package
        self.edits: ContentEdits | None = None

    def query(self, request: QueryRequest) -> QueryResult:
        navs = self.navs
        if request.resource is not None:
            reject_if(request.resource not in navs, "INVALID_TARGET", "Unknown navigation resource")
            navs = {request.resource: navs[request.resource]}
        if self.edits is None:
            self.edits = ContentEdits(self.package)
        edits = self.edits
        matches, next_offset = page_items(
            (
                entry
                for resource, format in navs.items()
                for entry, _ in entries(edits, resource, format, request.navigation_section)
            ),
            request,
            lambda entry: entry,
        )
        return QueryResult(navigation=matches, next_offset=next_offset)


def rename(edits: ContentEdits, op: models.NavigationRename) -> Change | None:
    resources = navigation_resources(edits.package)
    format = resources.get(op.resource)
    if format is None:
        raise EPUBError("INVALID_TARGET", "Resource is not a declared navigation document")
    for entry, node in entries(edits, op.resource, format, op.section):
        if entry.path != op.path:
            continue
        if entry.href != op.expected_href or entry.label != op.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Navigation href or label differs from expectation",
                {"actual": {"expected_href": entry.href, "expected": entry.label}},
            )
        if not entry.editable:
            raise EPUBError("UNSUPPORTED_TARGET", "Mixed markup navigation label is not editable")
        if entry.label == op.value:
            return None
        node.text = op.value
        edits.dirty.add(op.resource)
        return Change.at("navigation.label", op.resource, entry.label, op.value, path=entry.path)
    raise EPUBError("INVALID_TARGET", "Navigation path is not a label in the selected section")


def edit_tree(edits: ContentEdits, op: models.NavigationTreeEdit) -> Change:
    package = edits.package
    if package.version != "3.0" or navigation_resources(package) != {op.resource: "nav"}:
        raise EPUBError("UNSUPPORTED_TARGET", "Tree editing requires NAV without NCX")
    tree = edits.document(op.resource)
    root = section_list(tree, op.section)
    reject_if(root is None, "INVALID_TARGET", "Navigation section does not exist")
    before = node_sha256(root)
    require_target_digest(before, op.expected_sha256, "Navigation section digest differs")
    labels = {tuple(element_path(node)): node for node, _, _ in nav_nodes(root)}

    def target(path: list[int] | None) -> Any:
        label = labels.get(tuple(path or []))
        reject_if(label is None, "INVALID_TARGET", "Expected a navigation label path")
        return label

    def destination() -> Any:
        if op.parent_path is None:
            return root
        reject_if(op.section != "toc", "INVALID_NAVIGATION", "Nested editing requires a TOC")
        parent = target(op.parent_path).getparent()
        nested = parent.find(XHTML + "ol")
        return nested if nested is not None else etree.SubElement(parent, XHTML + "ol")

    def href_value() -> str:
        href = op.href
        if not href or UNSAFE_HREF.search(href):
            raise EPUBError("INVALID_TARGET", "Expected an explicit local href")
        try:
            parsed = urlsplit(href)
            if parsed.scheme or parsed.netloc or parsed.query or not parsed.path:
                raise ValueError("Expected a local document path")
            resource = resolve_resource(op.resource, parsed.path)
            if resource not in {entry.resource for entry in package.reading_order()}:
                raise ValueError("Target is not in the spine")
            if parsed.fragment:
                anchor = decode_fragment(parsed.fragment)
                target_tree = edits.document(resource)
                anchors = target_tree.xpath("//*[@id=$anchor or @xml:id=$anchor]", anchor=anchor)
                if len(anchors) != 1:
                    raise ValueError("Target anchor is missing or ambiguous")
        except ValueError as exc:
            raise EPUBError("INVALID_TARGET", str(exc)) from exc
        return href

    def insert(ordered: Any, item: Any) -> None:
        siblings = ordered.findall(XHTML + "li")
        position = op.position
        if position is None or position > len(siblings):
            raise EPUBError("INVALID_TARGET", "Navigation position is out of range")
        if position == len(siblings):
            ordered.append(item)
        else:
            siblings[position].addprevious(item)

    if op.operation == "navigation.node_add":
        if not op.label or not op.label.strip():
            raise EPUBError("INVALID_TARGET", "Addition requires a new label")
        item = nav_item(href_value(), op.label)
        insert(destination(), item)
    else:
        label = target(op.path)
        if op.operation == "navigation.target_replace":
            reject_if(label.tag != XHTML + "a", "INVALID_TARGET", "Expected an existing anchor")
            label.set("href", href_value())
        else:
            item = label.getparent()
            old = item.getparent()
            ordered = destination() if op.operation == "navigation.node_move" else None
            if ordered is not None and (ordered is item or item in ordered.iterancestors()):
                raise EPUBError("INVALID_TARGET", "Cannot move into a descendant")
            detach_node(item)
            if ordered is not None:
                insert(ordered, item)
            prune_list(old, root)
    rows = list(nav_nodes(root))
    if not rows or any(
        node.tag == XHTML + "span" and node.getparent().find(XHTML + "ol") is None
        for node, _, _ in rows
    ):
        raise EPUBError("INVALID_NAVIGATION", "Navigation must retain valid entries")
    edits.dirty.add(op.resource)
    return Change.at(op.operation, op.resource, before, node_sha256(root), path=op.path)
