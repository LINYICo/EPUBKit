from typing import Any
from urllib.parse import urlsplit

from epubkit.book.archive import has_member
from epubkit.book.package import DC, OPF, Package, detach_node, parse_xml
from epubkit.book.paths import resolve_resource
from epubkit.models import (
    Change,
    EPUBError,
    IdentifierReplace,
    MetadataNodeEdit,
    QueryRequest,
    QueryResult,
)
from epubkit.tools.content.document import (
    ContentEdits,
    element_path,
    locate_element,
    node_markup,
    query_node_rows,
    slot_digest,
)
from epubkit.tools.navigation import NCX, navigation_resources, read_navigation

XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
MODIFIED = "dcterms:modified"


def query_metadata(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource not in {None, package.path}:
        raise EPUBError("INVALID_TARGET", "Metadata belongs to the package resource")
    nodes = [package.metadata, *package.metadata.iterchildren(tag="*")]
    if request.path is not None:
        target = locate_element(package.tree, request.path)
        if (
            target is not package.metadata
            and target.getparent() is not package.metadata
        ):
            raise EPUBError("INVALID_TARGET", "Expected metadata or direct child")
        nodes = [target]
    return query_node_rows(package.path, nodes, request)


def is_editable(node: Any) -> bool:
    return (
        isinstance(node.tag, str)
        and (node.tag.startswith(DC) or node.tag in {OPF + "meta", OPF + "link"})
        and node.tag != DC + "identifier"
        and node.get("property") != MODIFIED
        and len(node) == 0
    )


def require_epub3(package: Package) -> None:
    if package.version != "3.0":
        raise EPUBError(
            "UNSUPPORTED_VERSION", "Migrate to EPUB 3.3 before metadata node editing"
        )


def fragment(package: Package, markup: str) -> Any:
    root = parse_xml(markup.encode("utf-8")).getroot()
    if (
        not is_editable(root)
        or root.getprevious() is not None
        or root.getnext() is not None
        or root.get(XML_ID) is not None
        or root.get("{http://www.w3.org/XML/1998/namespace}base") is not None
    ):
        raise EPUBError(
            "INVALID_METADATA", "Expected one supported plain metadata element"
        )
    if root.tag == OPF + "meta" and (
        not root.get("property")
        or root.get("name") is not None
        or root.get("content") is not None
    ):
        raise EPUBError("INVALID_METADATA", "Expected EPUB 3 property metadata")
    refines = root.get("refines")
    if refines is not None and (
        not refines.startswith("#")
        or refines[1:] not in package.tree.xpath("//@id | //@xml:id")
        or refines[1:] == root.get("id")
    ):
        raise EPUBError(
            "INVALID_METADATA",
            "Refines must target an existing distinct package ID",
        )
    if root.tag == OPF + "link":
        href = root.get("href", "")
        if not href or not root.get("rel", "").strip() or (root.text or "").strip():
            raise EPUBError("INVALID_METADATA", "Expected an empty metadata link")
        if any(ord(char) <= 32 or ord(char) == 127 for char in href):
            raise EPUBError("INVALID_METADATA", "Unsafe metadata link URI")
        try:
            parsed = urlsplit(href)
        except ValueError as exc:
            raise EPUBError("INVALID_METADATA", "Invalid metadata link URI") from exc
        if parsed.scheme or parsed.netloc:
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise EPUBError("INVALID_METADATA", "Unsupported metadata link URI")
        elif not has_member(package.archive, resolve_resource(package.path, href)):
            raise EPUBError("INVALID_METADATA", "Metadata link target is missing")
    elif not (root.text or "").strip():
        raise EPUBError("INVALID_METADATA", "Metadata value must be nonempty")
    return root


def edit_metadata(package: Package, operation: MetadataNodeEdit) -> Change | None:
    require_epub3(package)
    node = locate_element(package.tree, operation.path)
    before = node_markup(node)
    if slot_digest(before) != operation.expected_sha256:
        raise EPUBError(
            "STALE_TARGET",
            "Metadata node digest differs",
            {"actual": {"expected_sha256": slot_digest(before)}},
        )
    if operation.operation == "metadata.node_add":
        if (
            node is not package.metadata
            or operation.markup is None
            or operation.position is None
            or operation.position > len(node)
        ):
            raise EPUBError(
                "INVALID_METADATA",
                "Addition requires metadata parent, markup and position",
            )
        node.insert(operation.position, fragment(package, operation.markup))
        after = node_markup(node)
    else:
        if (
            node.getparent() is not package.metadata
            or not is_editable(node)
            or operation.position is not None
        ):
            raise EPUBError(
                "INVALID_METADATA", "Expected editable direct metadata child"
            )
        if operation.operation == "metadata.node_replace":
            if operation.markup is None:
                raise EPUBError("INVALID_METADATA", "Replacement requires markup")
            new = fragment(package, operation.markup)
            if (
                node.get("id") != new.get("id")
                or node.get(XML_ID) is not None
                or node.tag != new.tag
            ):
                raise EPUBError(
                    "REFERENCED_METADATA",
                    "Replacement must preserve element type and ID",
                )
            new.tail = node.tail
            package.metadata.replace(node, new)
            after = node_markup(new)
        else:
            if (
                operation.markup is not None
                or node.get("id") is not None
                or node.get(XML_ID) is not None
            ):
                raise EPUBError(
                    "REFERENCED_METADATA", "Cannot remove identified metadata"
                )
            if (
                node.tag in {DC + "title", DC + "language"}
                and len(package.metadata.findall(node.tag)) == 1
            ):
                raise EPUBError(
                    "REQUIRED_METADATA", "Cannot remove last required metadata"
                )
            detach_node(node)
            after = None
    ids = package.tree.xpath("//@id | //@xml:id")
    if len(ids) != len(set(ids)):
        raise EPUBError("DUPLICATE_ID", "Metadata edit introduces duplicate IDs")
    if after == before:
        return None
    package.dirty = True
    return Change(
        field=operation.operation,
        before=operation.expected_sha256,
        after=slot_digest(after) if after is not None else None,
        path=operation.path,
        resource=package.path,
    )


def replace_identifier(
    edits: ContentEdits, operation: IdentifierReplace
) -> Change | None:
    package = edits.package
    require_epub3(package)
    matches = [
        node
        for node in package.metadata.findall(DC + "identifier")
        if node.get("id") == operation.id
    ]
    if len(matches) != 1 or len(matches[0]) or matches[0].text != operation.expected:
        raise EPUBError("STALE_TARGET", "Identifier ID or expected value differs")
    if (
        not operation.id
        or len(
            package.tree.xpath(
                "//@id[.=$identifier] | //@xml:id[.=$identifier]",
                identifier=operation.id,
            )
        )
        != 1
    ):
        raise EPUBError("AMBIGUOUS_TARGET", "Identifier must have a unique package ID")
    if not operation.value.strip():
        raise EPUBError("INVALID_METADATA", "Identifier value cannot be blank")
    if operation.value == operation.expected:
        return None
    if any(
        node.text == operation.value
        for node in package.metadata.findall(DC + "identifier")
    ):
        raise EPUBError("DUPLICATE_VALUE", "Identifier value already exists")
    if package.tree.getroot().get("unique-identifier") == operation.id:
        declared = {
            item.resource
            for item in package.resources()
            if item.media_type == "application/x-dtbncx+xml"
        }
        ncx = {
            resource
            for resource, kind in navigation_resources(package).items()
            if kind == "ncx"
        }
        if declared != ncx:
            raise EPUBError(
                "INCOMPLETE_REFERENCES", "Unassociated NCX requires identifier analysis"
            )
        for resource in ncx:
            tree = read_navigation(edits, resource, "ncx")
            uid = tree.xpath(
                "./n:head/n:meta[@name='dtb:uid']", namespaces={"n": NCX[1:-1]}
            )
            if len(uid) != 1 or uid[0].get("content") != operation.expected:
                raise EPUBError(
                    "STALE_TARGET", "NCX UID differs from primary identifier"
                )
            uid[0].set("content", operation.value)
            edits.dirty.add(resource)
    matches[0].text = operation.value
    package.dirty = True
    return Change(
        field="metadata.identifier",
        before=operation.expected,
        after=operation.value,
        resource=package.path,
        path=element_path(matches[0]),
    )
