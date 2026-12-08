import hashlib
from collections.abc import Iterator
from typing import Any, Literal

from epubkit.book.archive import read_xml
from epubkit.book.package import Package, etree, parse_xml
from epubkit.models import (
    Change,
    EPUBError,
    QueryRequest,
    QueryResult,
    TextLocation,
    TextMatch,
    TextReplace,
)

XHTML = "{http://www.w3.org/1999/xhtml}"
EXCLUDED = {"script", "style", "textarea", "template", "noscript"}


def slot_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def read_document(package: Package, resource: str) -> Any:
    tree = parse_xml(read_xml(package.archive, resource), xhtml=True)
    if tree.getroot().tag != XHTML + "html" or len(tree.getroot().findall(XHTML + "body")) != 1:
        raise EPUBError("INVALID_XHTML", "Expected XHTML html and one body")
    return tree


def eligible(node: Any) -> bool:
    for ancestor in (node, *node.iterancestors()):
        if not isinstance(ancestor.tag, str) or not ancestor.tag.startswith(XHTML):
            return False
        name = ancestor.tag[len(XHTML):]
        if name in EXCLUDED:
            return False
        if name == "body":
            return ancestor.getparent().tag == XHTML + "html"
    return False


def slots(tree: Any) -> Iterator[tuple[Any, Literal["text", "tail"], str]]:
    body = tree.getroot().find(XHTML + "body")
    for event, node in etree.iterwalk(body, events=("start", "end")):
        if not isinstance(node.tag, str):
            continue
        if event == "start" and node.text and eligible(node):
            yield node, "text", node.text
        if event == "end" and node is not body and node.tail and eligible(node.getparent()):
            yield node, "tail", node.tail


def element_path(node: Any) -> list[int]:
    path = []
    while node.getparent() is not None:
        path.append(1 + sum(1 for sibling in node.itersiblings(preceding=True)
                            if isinstance(sibling.tag, str)))
        node = node.getparent()
    return list(reversed(path))


def locate_element(tree: Any, path: list[int]) -> Any:
    node = tree.getroot()
    for index in path:
        nodes = node.xpath(f"./*[{index}]")
        if len(nodes) != 1:
            raise EPUBError("STALE_TARGET", "Element path no longer exists")
        node = nodes[0]
    return node


def locate(tree: Any, target: TextLocation) -> Any:
    node = locate_element(tree, target.path)
    owner = node if target.slot == "text" else node.getparent()
    if owner is None or not eligible(owner):
        raise EPUBError("INVALID_TARGET", "Text slot is outside editable XHTML body content")
    return node


def query_content(package: Package, request: QueryRequest) -> QueryResult:
    documents = package.documents()
    if request.resource is not None:
        documents = [doc for doc in documents if doc.resource == request.resource]
        if not documents:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared XHTML document")
    if request.text is None:
        end = request.offset + request.limit
        return QueryResult(
            documents=documents[request.offset:end],
            next_offset=end if end < len(documents) else None,
        )
    matches = []
    skipped = 0
    for doc in documents:
        tree = read_document(package, doc.resource)
        for node, slot, value in slots(tree):
            start = 0
            location = None
            checksum = None
            while (position := value.find(request.text, start)) != -1:
                start = position + len(request.text)
                if skipped < request.offset:
                    skipped += 1
                    continue
                if len(matches) == request.limit:
                    return QueryResult(matches=matches, next_offset=request.offset + request.limit)
                if location is None:
                    location = TextLocation(resource=doc.resource, path=element_path(node), slot=slot)
                    checksum = slot_digest(value)
                if checksum is None:
                    raise RuntimeError("Missing text digest")
                matches.append(TextMatch(
                    target=location, slot_sha256=checksum, offset=position,
                    expected=request.text,
                    context=value[max(0, position - 80):start + 80],
                ))
    return QueryResult(matches=matches)


class ContentEdits:
    def __init__(self, package: Package):
        self.package = package
        self.documents = {doc.resource for doc in package.documents()}
        self.trees: dict[str, Any] = {}
        self.dirty: set[str] = set()

    def document(self, resource: str) -> Any:
        if resource not in self.documents:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared XHTML document")
        if resource not in self.trees:
            self.trees[resource] = read_document(self.package, resource)
        return self.trees[resource]

    def replace(self, operation: TextReplace) -> Change | None:
        resource = operation.target.resource
        node = locate(self.document(resource), operation.target)
        value = getattr(node, operation.target.slot) or ""
        end = operation.offset + len(operation.expected)
        if (
            slot_digest(value) != operation.slot_sha256
            or value[operation.offset:end] != operation.expected
        ):
            raise EPUBError("STALE_TARGET", "Text slot digest or expected text differs")
        if operation.value == operation.expected:
            return None
        setattr(node, operation.target.slot, value[:operation.offset] + operation.value + value[end:])
        self.dirty.add(resource)
        return Change(
            field="content.text", before=operation.expected, after=operation.value,
            resource=resource, target=operation.target, offset=operation.offset,
        )

    def flush(self, overlay: dict[str, bytes]) -> None:
        for resource in self.dirty:
            overlay[resource] = etree.tostring(
                self.trees[resource], encoding="UTF-8", xml_declaration=True,
            )
