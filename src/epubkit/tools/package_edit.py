from typing import Any

from epubkit import models
from epubkit.book.package import OPF, Package, detach_node, etree
from epubkit.models import Change, EPUBError, QueryRequest, QueryResult
from epubkit.models.base import reject_if, require_target_digest
from epubkit.tools.content import document


def query_package_nodes(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource not in {None, package.path}:
        raise EPUBError("INVALID_TARGET", "Expected the package resource")
    root = package.metadata if request.kind == "metadata" else package.tree.getroot()
    nodes = [root, *root.iterchildren(tag="*")]
    if request.kind == "package":
        for parent in nodes[1:]:
            if parent.tag in {OPF + "metadata", OPF + "manifest", OPF + "spine"}:
                nodes.extend(parent.iterchildren(tag="*"))
    if request.path is not None:
        node = document.locate_element(package.tree, request.path)
        reject_if(node not in nodes, "INVALID_TARGET", "Expected a package structure node")
        nodes = [node]
    return document.query_node_rows(package.path, nodes, request)


def guard(node: Any, expected: str) -> str:
    return require_target_digest(
        document.node_sha256(node), expected, "Package node digest differs"
    )


def check_fallbacks(package: Package) -> None:
    items = package.manifest_items()
    checked: set[str] = set()
    for identifier in items:
        seen: set[str] = set()
        target: str | None = identifier
        while target is not None and target not in checked:
            if target not in items or target in seen:
                raise EPUBError("INVALID_MANIFEST", "Missing or cyclic fallback")
            seen.add(target)
            target = items[target].get("fallback")
        checked.update(seen)


def check_spine(package: Package) -> None:
    order = package.reading_order()
    if not order or not any(entry.linear for entry in order):
        raise EPUBError("INVALID_SPINE", "At least one linear item is required")


def edit_package(
    package: Package, op: models.PackageAttribute | models.SpineItemEdit
) -> Change | None:
    reject_if(package.version != "3.0", "UNSUPPORTED_VERSION", "Migrate before package editing")
    root = package.tree.getroot()
    spine = package.spine_node()
    if isinstance(op, models.PackageAttribute):
        node = document.locate_element(package.tree, op.path)
        before = guard(node, op.expected_sha256)
        name, value = op.name, op.value
        allowed = set()
        if node is root:
            allowed = {"prefix", "dir", "{http://www.w3.org/XML/1998/namespace}lang"}
        elif node is spine:
            allowed = {"page-progression-direction"}
        elif node.getparent() is spine and node.tag == OPF + "itemref":
            allowed = {"linear", "properties"}
        elif node.tag == OPF + "item" and node.getparent() is root.find(OPF + "manifest"):
            allowed = {"properties", "fallback", "media-overlay"}
        reject_if(name not in allowed, "INVALID_TARGET", "Attribute is not editable here")
        actual = node.get(name)
        if actual != op.expected:
            raise EPUBError(
                "STALE_TARGET", "Package attribute differs", {"actual": {"expected": actual}}
            )
        if actual == value:
            return None
        if value is not None and not value.strip():
            raise EPUBError("INVALID_TARGET", "Use null to remove an attribute")
        if name == "properties":
            tokens = (value or "").split()
            special = {"cover-image", "nav"}
            if len(tokens) != len(set(tokens)) or (
                node.tag == OPF + "item"
                and set(tokens) & special != set((actual or "").split()) & special
            ):
                raise EPUBError("INVALID_MANIFEST", "Duplicate or changed special properties")
        if name == "linear" and value not in {None, "yes", "no"}:
            raise EPUBError("INVALID_SPINE", "Expected yes or no")
        if name == "media-overlay" and value is not None:
            item = package.manifest_items().get(value)
            if item is None or item.get("media-type") != "application/smil+xml":
                raise EPUBError("INVALID_MANIFEST", "Expected a declared SMIL item")
        if value is None:
            del node.attrib[name]
        else:
            node.set(name, value)
        if name == "fallback":
            check_fallbacks(package)
        if name == "linear":
            check_spine(package)
        after = document.node_sha256(node)
        path = op.path
    else:
        entries = spine.findall(OPF + "itemref")
        matches = [item for item in entries if item.get("idref") == op.idref]
        if op.operation == "spine.item_add":
            before = guard(spine, op.expected_sha256)
            item = package.manifest_items().get(op.idref)
            if matches or item is None or op.position is None or op.position > len(entries):
                raise EPUBError("INVALID_SPINE", "Invalid item or insertion position")
            package.manifest_resource(item)
            node = etree.Element(OPF + "itemref", idref=op.idref)
            if op.linear is not None:
                node.set("linear", op.linear)
            if op.properties:
                node.set("properties", op.properties)
            if op.position == len(entries):
                spine.append(node)
            else:
                entries[op.position].addprevious(node)
            path = document.element_path(node)
            after = document.node_sha256(node)
        else:
            reject_if(len(matches) != 1, "INVALID_SPINE", "Expected one existing itemref")
            node = matches[0]
            before = guard(node, op.expected_sha256)
            if (
                node.get("id") is not None
                or node.get("{http://www.w3.org/XML/1998/namespace}id") is not None
            ):
                raise EPUBError("REFERENCED_RESOURCE", "Cannot remove identified itemref")
            path = document.element_path(node)
            detach_node(node)
            after = None
        check_spine(package)
    package.dirty = True
    return Change.at(op.operation, package.path, before, after, path=path)
