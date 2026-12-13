from typing import Any
from urllib.parse import urlsplit

from epubkit import models
from epubkit.book.archive import has_member
from epubkit.book.package import DC, OPF, Package, parse_xml
from epubkit.book.paths import UNSAFE_HREF, is_http_link, resolve_resource
from epubkit.models import Change, EPUBError
from epubkit.models.base import reject_if, require_target_digest
from epubkit.tools.content import document
from epubkit.tools.navigation import NCX, navigation_resources, read_navigation

XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
MODIFIED = "dcterms:modified"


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
        raise EPUBError("UNSUPPORTED_VERSION", "Migrate to EPUB 3.3 before metadata node editing")


def fragment(package: Package, markup: str) -> Any:
    root = parse_xml(markup.encode("utf-8")).getroot()
    if (
        not is_editable(root)
        or root.getprevious() is not None
        or root.getnext() is not None
        or root.get(XML_ID) is not None
        or root.get("{http://www.w3.org/XML/1998/namespace}base") is not None
    ):
        raise EPUBError("INVALID_METADATA", "Expected one supported plain metadata element")
    if root.tag == OPF + "meta" and (
        not root.get("property") or root.get("name") is not None or root.get("content") is not None
    ):
        raise EPUBError("INVALID_METADATA", "Expected EPUB 3 property metadata")
    refines = root.get("refines")
    if refines is not None and (
        not refines.startswith("#")
        or refines[1:] not in package.tree.xpath("//@id | //@xml:id")
        or refines[1:] == root.get("id")
    ):
        raise EPUBError("INVALID_METADATA", "Refines must target an existing distinct package ID")
    if root.tag == OPF + "link":
        href = root.get("href", "")
        if not href or not root.get("rel", "").strip() or (root.text or "").strip():
            raise EPUBError("INVALID_METADATA", "Expected an empty metadata link")
        reject_if(UNSAFE_HREF.search(href), "INVALID_METADATA", "Unsafe metadata link URI")
        try:
            parsed = urlsplit(href)
        except ValueError as exc:
            raise EPUBError("INVALID_METADATA", "Invalid metadata link URI") from exc
        if parsed.scheme or parsed.netloc:
            reject_if(not is_http_link(parsed), "INVALID_METADATA", "Unsupported metadata link URI")
        elif not has_member(package.archive, resolve_resource(package.path, href)):
            raise EPUBError("INVALID_METADATA", "Metadata link target is missing")
    elif not (root.text or "").strip():
        raise EPUBError("INVALID_METADATA", "Metadata value must be nonempty")
    return root


def edit_metadata(package: Package, op: models.MetadataNodeEdit) -> Change | None:
    require_epub3(package)
    node = document.locate_element(package.tree, op.path)
    before = document.node_markup(node)
    require_target_digest(
        document.slot_digest(before), op.expected_sha256, "Metadata node digest differs"
    )
    if op.position is not None:
        if node is not package.metadata or op.position > len(node):
            raise EPUBError("INVALID_METADATA", "Invalid metadata parent or position")
    elif node.getparent() is not package.metadata or not is_editable(node):
        raise EPUBError("INVALID_METADATA", "Expected editable direct metadata child")
    new = fragment(package, op.markup) if op.markup is not None else None
    if new is None:
        if node.get("id") is not None or node.get(XML_ID) is not None:
            raise EPUBError("REFERENCED_METADATA", "Cannot remove identified metadata")
        if (
            node.tag in {DC + "title", DC + "language"}
            and len(package.metadata.findall(node.tag)) == 1
        ):
            raise EPUBError("REQUIRED_METADATA", "Cannot remove last required metadata")
    elif op.position is None and (
        node.get("id") != new.get("id") or node.get(XML_ID) is not None or node.tag != new.tag
    ):
        raise EPUBError("REFERENCED_METADATA", "Replacement must preserve element type and ID")
    change = document.edit_markup(package.tree, node, op, package.path, before, new)
    if change is not None:
        package.dirty = True
    return change


def replace_identifier(edits: document.ContentEdits, op: models.IdentifierReplace) -> Change | None:
    package = edits.package
    require_epub3(package)
    matches = [
        node for node in package.metadata.findall(DC + "identifier") if node.get("id") == op.id
    ]
    if len(matches) != 1 or len(matches[0]) or matches[0].text != op.expected:
        raise EPUBError("STALE_TARGET", "Identifier ID or expected value differs")
    if (
        not op.id
        or len(
            package.tree.xpath("//@id[.=$identifier] | //@xml:id[.=$identifier]", identifier=op.id)
        )
        != 1
    ):
        raise EPUBError("AMBIGUOUS_TARGET", "Identifier must have a unique package ID")
    reject_if(not op.value.strip(), "INVALID_METADATA", "Identifier value cannot be blank")
    if op.value == op.expected:
        return None
    if any(node.text == op.value for node in package.metadata.findall(DC + "identifier")):
        raise EPUBError("DUPLICATE_VALUE", "Identifier value already exists")
    if package.tree.getroot().get("unique-identifier") == op.id:
        declared = {
            item.resource
            for item in package.resources()
            if item.media_type == "application/x-dtbncx+xml"
        }
        ncx = {
            resource for resource, kind in navigation_resources(package).items() if kind == "ncx"
        }
        if declared != ncx:
            raise EPUBError(
                "INCOMPLETE_REFERENCES", "Unassociated NCX requires identifier analysis"
            )
        for resource in ncx:
            tree = read_navigation(edits, resource, "ncx")
            uid = tree.xpath("./n:head/n:meta[@name='dtb:uid']", namespaces={"n": NCX[1:-1]})
            if len(uid) != 1 or uid[0].get("content") != op.expected:
                raise EPUBError("STALE_TARGET", "NCX UID differs from primary identifier")
            uid[0].set("content", op.value)
            edits.dirty.add(resource)
    matches[0].text = op.value
    package.dirty = True
    return Change.at(
        "metadata.identifier",
        package.path,
        op.expected,
        op.value,
        path=document.element_path(matches[0]),
    )
