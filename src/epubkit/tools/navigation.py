from collections.abc import Iterator
from typing import Any, Literal
from urllib.parse import urlsplit

from epubkit.book.archive import read_xml
from epubkit.book.package import Package, detach_node, etree, parse_xml
from epubkit.book.paths import decode_fragment, resolve_resource
from epubkit.models import (
    Change,
    EPUBError,
    NavigationEntry,
    NavigationRename,
    NavigationTreeEdit,
    QueryRequest,
    QueryResult,
)
from epubkit.tools.content.document import (
    XHTML,
    ContentEdits,
    element_path,
    node_sha256,
)

NCX = "{http://www.daisy.org/z3986/2005/ncx/}"
EPUB_TYPE = "{http://www.idpf.org/2007/ops}type"
NavFormat = Literal["nav", "ncx"]
NavSection = Literal["toc", "landmarks", "page-list"]
NAV_SECTIONS: tuple[NavSection, ...] = ("toc", "landmarks", "page-list")


def navigation_resources(package: Package) -> dict[str, NavFormat]:
    items = package.manifest_items()
    navs = [
        item for item in items.values() if "nav" in item.get("properties", "").split()
    ]
    result: dict[str, NavFormat] = {}
    if package.version == "3.0":
        if len(navs) != 1 or navs[0].get("media-type") != "application/xhtml+xml":
            raise EPUBError(
                "INVALID_NAVIGATION", "Expected one EPUB 3 navigation document"
            )
        result[package.manifest_resource(navs[0])] = "nav"
    toc = package.spine_node().get("toc")
    if toc:
        if (
            toc not in items
            or items[toc].get("media-type") != "application/x-dtbncx+xml"
        ):
            raise EPUBError("INVALID_NAVIGATION", "Invalid NCX spine reference")
        resource = package.manifest_resource(items[toc])
        if resource in result:
            raise EPUBError("INVALID_NAVIGATION", "Conflicting navigation resources")
        result[resource] = "ncx"
    elif package.version == "2.0":
        raise EPUBError("INVALID_NAVIGATION", "EPUB 2 spine has no NCX reference")
    return result


def read_navigation(edits: ContentEdits, resource: str, format: NavFormat) -> Any:
    if format == "nav":
        return edits.document(resource)
    if resource not in edits.trees:
        tree = parse_xml(read_xml(edits.package.archive, resource), ncx=True)
        if tree.getroot().tag != NCX + "ncx":
            raise EPUBError("INVALID_NAVIGATION", "Invalid NCX root")
        edits.trees[resource] = tree
    return edits.trees[resource]


def section_list(tree: Any, section: NavSection) -> Any:
    body = tree.getroot().find(XHTML + "body")
    tocs = [
        node
        for node in body.iter(XHTML + "nav")
        if section in node.get(EPUB_TYPE, "").split()
    ]
    if not tocs and section != "toc":
        return None
    if len(tocs) != 1:
        raise EPUBError("INVALID_NAVIGATION", f"Expected one {section} nav")
    lists = tocs[0].findall(XHTML + "ol")
    if len(lists) != 1:
        raise EPUBError("INVALID_NAVIGATION", "Expected one top-level toc list")
    return lists[0]


def nav_nodes(
    tree: Any, section: NavSection = "toc"
) -> Iterator[tuple[Any, str | None, int]]:
    ordered = section_list(tree, section)
    if ordered is None:
        return

    def walk(ordered: Any, depth: int) -> Iterator[tuple[Any, str | None, int]]:
        for item in ordered.findall(XHTML + "li"):
            labels = [
                child for child in item if child.tag in (XHTML + "a", XHTML + "span")
            ]
            nested = item.findall(XHTML + "ol")
            if len(labels) != 1 or len(nested) > 1:
                raise EPUBError("INVALID_NAVIGATION", "Ambiguous toc list item")
            label = labels[0]
            href = label.get("href") if label.tag == XHTML + "a" else None
            if label.tag == XHTML + "a" and not href:
                raise EPUBError("INVALID_NAVIGATION", "Missing toc href")
            yield label, href, depth
            if nested:
                yield from walk(nested[0], depth + 1)

    yield from walk(ordered, 0)


def ncx_nodes(tree: Any) -> Iterator[tuple[Any, str | None, int]]:
    maps = tree.getroot().findall(NCX + "navMap")
    if len(maps) != 1:
        raise EPUBError("INVALID_NAVIGATION", "Expected one NCX navMap")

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
) -> Iterator[tuple[NavigationEntry, Any]]:
    tree = read_navigation(edits, resource, format)
    for part in NAV_SECTIONS if section == "all" else (section,):
        if format == "ncx" and part != "toc":
            continue
        root = section_list(tree, part) if format == "nav" else None
        checksum = node_sha256(root) if root is not None else None
        nodes = nav_nodes(tree, part) if format == "nav" else ncx_nodes(tree)
        for node, href, depth in nodes:
            yield (
                NavigationEntry(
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


def query_navigation(package: Package, request: QueryRequest) -> QueryResult:
    navs = navigation_resources(package)
    if request.resource is not None:
        if request.resource not in navs:
            raise EPUBError("INVALID_TARGET", "Unknown navigation resource")
        navs = {request.resource: navs[request.resource]}
    edits = ContentEdits(package)
    matches = []
    skipped = 0
    more = False
    for resource, format in navs.items():
        for entry, _ in entries(edits, resource, format, request.navigation_section):
            if skipped < request.offset:
                skipped += 1
                continue
            if len(matches) == request.limit:
                more = True
                break
            matches.append(entry)
        if more:
            break
    return QueryResult(
        navigation=matches,
        next_offset=request.offset + request.limit if more else None,
    )


def rename(edits: ContentEdits, operation: NavigationRename) -> Change | None:
    resources = navigation_resources(edits.package)
    format = resources.get(operation.resource)
    if format is None:
        raise EPUBError(
            "INVALID_TARGET", "Resource is not a declared navigation document"
        )
    for entry, node in entries(edits, operation.resource, format, operation.section):
        if entry.path != operation.path:
            continue
        if entry.href != operation.expected_href or entry.label != operation.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Navigation href or label differs from expectation",
                {"actual": {"expected_href": entry.href, "expected": entry.label}},
            )
        if not entry.editable:
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Mixed markup navigation label is not editable"
            )
        if entry.label == operation.value:
            return None
        node.text = operation.value
        edits.dirty.add(operation.resource)
        return Change(
            field="navigation.label",
            before=entry.label,
            after=operation.value,
            resource=operation.resource,
            path=entry.path,
        )
    raise EPUBError(
        "INVALID_TARGET", "Navigation path is not a label in the selected section"
    )


def edit_tree(edits: ContentEdits, operation: NavigationTreeEdit) -> Change:
    package = edits.package
    if package.version != "3.0" or navigation_resources(package) != {
        operation.resource: "nav"
    }:
        raise EPUBError("UNSUPPORTED_TARGET", "Tree editing requires NAV without NCX")
    tree = edits.document(operation.resource)
    root = section_list(tree, operation.section)
    if root is None:
        raise EPUBError("INVALID_TARGET", "Navigation section does not exist")
    before = node_sha256(root)
    if before != operation.expected_sha256:
        raise EPUBError(
            "STALE_TARGET",
            "Navigation section digest differs",
            {"actual": {"expected_sha256": before}},
        )
    labels = {
        tuple(element_path(node)): node
        for node, _, _ in nav_nodes(tree, operation.section)
    }

    def target(path: list[int] | None) -> Any:
        label = labels.get(tuple(path or []))
        if label is None:
            raise EPUBError("INVALID_TARGET", "Expected a navigation label path")
        return label

    def destination() -> Any:
        if operation.parent_path is None:
            return root
        if operation.section != "toc":
            raise EPUBError("INVALID_NAVIGATION", "Nested editing requires a TOC")
        parent = target(operation.parent_path).getparent()
        nested = parent.find(XHTML + "ol")
        if nested is None:
            nested = etree.SubElement(parent, XHTML + "ol")
        return nested

    def href_value() -> str:
        href = operation.href
        if not href or any(ord(char) <= 32 or ord(char) == 127 for char in href):
            raise EPUBError("INVALID_TARGET", "Expected an explicit local href")
        try:
            parsed = urlsplit(href)
            if parsed.scheme or parsed.netloc or parsed.query or not parsed.path:
                raise ValueError("Expected a local document path")
            resource = resolve_resource(operation.resource, parsed.path)
            if resource not in {entry.resource for entry in package.reading_order()}:
                raise ValueError("Target is not in the spine")
            if parsed.fragment:
                anchor = decode_fragment(parsed.fragment)
                target_tree = edits.document(resource)
                anchors = target_tree.xpath(
                    "//*[@id=$anchor or @xml:id=$anchor]", anchor=anchor
                )
                if len(anchors) != 1:
                    raise ValueError("Target anchor is missing or ambiguous")
        except ValueError as exc:
            raise EPUBError("INVALID_TARGET", str(exc)) from exc
        return href

    def insert(ordered: Any, item: Any) -> None:
        siblings = ordered.findall(XHTML + "li")
        position = operation.position
        if position is None or position > len(siblings):
            raise EPUBError("INVALID_TARGET", "Navigation position is out of range")
        if position == len(siblings):
            ordered.append(item)
        else:
            siblings[position].addprevious(item)

    def prune(ordered: Any) -> None:
        if ordered is not root and not ordered.findall(XHTML + "li"):
            if len(ordered) or ordered.attrib or (ordered.text or "").strip():
                raise EPUBError(
                    "UNSUPPORTED_TARGET", "Cannot discard nonempty list metadata"
                )
            detach_node(ordered)

    if operation.operation == "navigation.node_add":
        if operation.path is not None or not (operation.label or "").strip():
            raise EPUBError("INVALID_TARGET", "Addition requires a new label")
        item = etree.Element(XHTML + "li")
        label = etree.SubElement(item, XHTML + "a", href=href_value())
        label.text = operation.label
        insert(destination(), item)
    else:
        label = target(operation.path)
        item = label.getparent()
        if operation.label is not None:
            raise EPUBError("INVALID_TARGET", "Use navigation.rename for labels")
        if operation.operation == "navigation.target_replace":
            if (
                label.tag != XHTML + "a"
                or operation.position is not None
                or operation.parent_path is not None
            ):
                raise EPUBError("INVALID_TARGET", "Expected an existing anchor")
            label.set("href", href_value())
        elif operation.operation == "navigation.node_remove":
            if any(
                value is not None
                for value in (operation.href, operation.position, operation.parent_path)
            ):
                raise EPUBError("INVALID_TARGET", "Removal only requires a label path")
            old = item.getparent()
            detach_node(item)
            prune(old)
        else:
            if operation.href is not None:
                raise EPUBError("INVALID_TARGET", "Move cannot replace a target")
            ordered = destination()
            if ordered is item or item in ordered.iterancestors():
                raise EPUBError("INVALID_TARGET", "Cannot move into a descendant")
            old = item.getparent()
            detach_node(item)
            insert(ordered, item)
            prune(old)
    rows = list(nav_nodes(tree, operation.section))
    if not rows or any(
        node.tag == XHTML + "span" and node.getparent().find(XHTML + "ol") is None
        for node, _, _ in rows
    ):
        raise EPUBError("INVALID_NAVIGATION", "Navigation must retain valid entries")
    edits.dirty.add(operation.resource)
    return Change(
        field=operation.operation,
        before=before,
        after=node_sha256(root),
        resource=operation.resource,
        path=operation.path,
    )
