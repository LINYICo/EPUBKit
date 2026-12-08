import posixpath
from copy import deepcopy
from pathlib import Path
from typing import Any

from epubkit.book.archive import MAX_XML_BYTES, member_digest, read_input
from epubkit.book.package import OPF, Package, etree
from epubkit.book.paths import relative_href, resolve_resource
from epubkit.models import (
    Change,
    ChapterAdd,
    ChapterMerge,
    ChapterRemove,
    ChapterSplit,
    CreateChapter,
    EPUBError,
    QueryRequest,
)
from epubkit.tools.content import XHTML, ContentEdits, read_document
from epubkit.tools.navigation import EPUB_TYPE, navigation_resources
from epubkit.tools.publication import import_chapter, xml_bytes
from epubkit.tools.resources import ReferenceScan


def check_references(
    package: Package,
    resource: str | None = None,
    *,
    count_targets: set[str] | None = None,
) -> ReferenceScan:
    request = QueryRequest(source="", kind="references", resource=resource, limit=3)
    scan = ReferenceScan(
        package, request=request, reject_external=True, count_targets=count_targets
    )
    scan.run()
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Chapter operation requires complete static reference coverage",
            {"issues": scan.issues},
        )
    return scan


def flat_navigation(package: Package, expected: list[str]) -> tuple[Any, Any, str, Any]:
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
        or set(spine.attrib)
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
    if len(navs) != 1 or next(iter(navs.values())) != "nav":
        raise EPUBError("UNSUPPORTED_NAVIGATION", "Expected only EPUB 3 NAV")
    resource = next(iter(navs))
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


def add_chapter(
    package: Package,
    operation: ChapterAdd,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
    inputs: list[tuple[Path, str]],
) -> Change:
    spine, ordered, nav_resource, tree = flat_navigation(
        package, operation.expected_order
    )
    check_references(package)
    if operation.position > len(spine) or not operation.resource.endswith(".xhtml"):
        raise EPUBError("INVALID_TARGET", "Invalid chapter position or extension")
    if any(
        name.casefold() == operation.resource.casefold()
        for name in package.archive.NameToInfo
    ):
        raise EPUBError("OUTPUT_CONFLICT", "Chapter path conflicts with archive")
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
    ordered.insert(operation.position, item)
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
    spine, ordered, nav_resource, tree = flat_navigation(
        package, operation.expected_order
    )
    if len(spine) <= 1:
        raise EPUBError("REQUIRED_CHAPTER", "Cannot remove the last chapter")
    matches = [
        item for item in package.resources() if item.resource == operation.resource
    ]
    if len(matches) != 1 or matches[0].media_type != "application/xhtml+xml":
        raise EPUBError("INVALID_TARGET", "Expected one declared XHTML chapter")
    identifier = matches[0].id
    if identifier not in operation.expected_order:
        raise EPUBError("INVALID_TARGET", "Resource is not in Spine")
    index = operation.expected_order.index(identifier)
    node = package.manifest_items()[identifier]
    if set(node.attrib) != {"id", "href", "media-type"} or len(node):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Chapter has additional manifest semantics"
        )
    if ordered[index][0].text != operation.expected_label:
        raise EPUBError("STALE_TARGET", "Chapter label differs from expectation")
    if member_digest(package.archive, operation.resource) != operation.expected_sha256:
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
    scan = check_references(package, operation.resource)
    expected = {
        (package.path, "href", node.get("href")),
        (nav_resource, "href", ordered[index][0].get("href")),
    }
    if (
        scan.matched_count != 2
        or {(ref.source, ref.attribute, ref.href) for ref in scan.references}
        != expected
    ):
        raise EPUBError(
            "REFERENCED_CHAPTER", "Chapter has additional incoming references"
        )
    node.getparent().remove(node)
    spine.remove(spine[index])
    ordered.remove(ordered[index])
    package.dirty = True
    overlay[nav_resource] = xml_bytes(tree)
    deletions.add(operation.resource)
    return Change(
        field="chapter.remove",
        before=operation.expected_label,
        after=None,
        resource=operation.resource,
    )


def plain_chapter(
    package: Package,
    resource: str,
    expected_digest: str,
    order: list[str],
    spine: Any,
    scan: ReferenceScan,
) -> tuple[int, Any, Any]:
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
    if scan.counts[resource] != 2:
        raise EPUBError(
            "REFERENCED_CHAPTER", "Chapter has additional incoming references"
        )
    tree = read_document(package, resource)
    root = tree.getroot()
    head = root.find(XHTML + "head")
    body = root.find(XHTML + "body")
    if (
        tree.docinfo.doctype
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


def split_chapter(
    package: Package,
    operation: ChapterSplit,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
) -> Change:
    spine, ordered, nav_resource, nav_tree = flat_navigation(
        package, operation.expected_order
    )
    scan = check_references(package, count_targets={operation.resource})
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
        or posixpath.dirname(operation.destination)
        != posixpath.dirname(operation.resource)
    ):
        raise EPUBError(
            "INVALID_TARGET",
            "Split requires a new XHTML path in the same directory and a title",
        )
    if any(
        name.casefold() == operation.destination.casefold()
        for name in package.archive.NameToInfo
    ):
        raise EPUBError("OUTPUT_CONFLICT", "Split destination conflicts with archive")
    body = tree.getroot().find(XHTML + "body")
    if operation.boundary >= len(body) or any(
        not isinstance(child.tag, str) or (child.tail or "").strip() for child in body
    ):
        raise EPUBError(
            "INVALID_BOUNDARY", "Split boundary must divide top-level body elements"
        )
    second = deepcopy(tree)
    second_body = second.getroot().find(XHTML + "body")
    for child in list(body)[operation.boundary :]:
        body.remove(child)
    for child in list(second_body)[: operation.boundary]:
        second_body.remove(child)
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
    ordered.insert(index + 1, item)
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
        package, operation.expected_order
    )
    scan = check_references(
        package, count_targets={operation.resource, operation.following}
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
    if following_index != index + 1 or posixpath.dirname(
        operation.resource
    ) != posixpath.dirname(operation.following):
        raise EPUBError(
            "INVALID_TARGET", "Merge requires adjacent chapters in the same directory"
        )
    root, other = first.getroot(), second.getroot()
    body, next_body = root.find(XHTML + "body"), other.find(XHTML + "body")
    if (
        root.attrib != other.attrib
        or body.attrib != next_body.attrib
        or head_signature(first) != head_signature(second)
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
    for child in list(next_body):
        body.append(child)
    node.getparent().remove(node)
    spine.remove(spine[following_index])
    ordered.remove(ordered[following_index])
    package.dirty = True
    overlay[operation.resource] = xml_bytes(first)
    overlay[nav_resource] = xml_bytes(nav_tree)
    deletions.add(operation.following)
    return Change(
        field="chapter.merge",
        before=operation.following,
        after=operation.resource,
        resource=operation.resource,
    )
