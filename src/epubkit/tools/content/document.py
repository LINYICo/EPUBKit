import hashlib
from collections.abc import Callable, Iterable, Iterator
from copy import deepcopy
from itertools import chain, islice
from sys import maxsize
from typing import Any, Literal

from epubkit.book.archive import read_xml
from epubkit.book.package import (
    Package,
    detach_node,
    etree,
    parse_xml,
    xml_bytes,
    xml_parser,
)
from epubkit.models import (
    AttributeEdit,
    Change,
    DocumentInfo,
    EPUBError,
    NodeEdit,
    NodeInfo,
    NodeTransfer,
    QueryRequest,
    QueryResult,
    TextLocation,
    TextMatch,
    TextRangeReplace,
    TextReplace,
)

XHTML = "{http://www.w3.org/1999/xhtml}"
EXCLUDED = {"script", "style", "textarea", "template", "noscript"}
RANGE_CONTAINERS = {
    XHTML + name
    for name in (
        "p",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "li",
        "dt",
        "dd",
        "div",
        "blockquote",
    )
}
RANGE_INLINE = {
    XHTML + name
    for name in (
        "span",
        "em",
        "strong",
        "b",
        "i",
        "u",
        "s",
        "sub",
        "sup",
        "small",
        "mark",
        "abbr",
        "cite",
        "q",
        "code",
        "kbd",
        "samp",
        "var",
        "time",
        "bdi",
        "bdo",
        "a",
        "del",
        "ins",
    )
}


def slot_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def read_document(package: Package, resource: str, parser: Any = None) -> Any:
    try:
        return parse_document(read_xml(package.archive, resource), parser)
    except EPUBError as exc:
        exc.details = {"resource": resource, **(exc.details or {})}
        raise


def parse_document(data: bytes, parser: Any = None) -> Any:
    tree = parse_xml(data, xhtml=True, parser=parser)
    if (
        tree.getroot().tag != XHTML + "html"
        or len(tree.getroot().findall(XHTML + "body")) != 1
    ):
        raise EPUBError("INVALID_XHTML", "Expected XHTML html and one body")
    return tree


def eligible(node: Any) -> bool:
    for ancestor in (node, *node.iterancestors()):
        if not isinstance(ancestor.tag, str) or not ancestor.tag.startswith(XHTML):
            return False
        name = ancestor.tag[len(XHTML) :]
        if name in EXCLUDED:
            return False
        if name == "body":
            return ancestor.getparent().tag == XHTML + "html"
    return False


def scoped_node(node: Any, scope: Literal["head", "body"]) -> bool:
    if scope == "body":
        return eligible(node)
    if not isinstance(node.tag, str):
        return False
    if node.tag == XHTML + "head":
        parent = node.getparent()
        return parent is not None and parent.tag == XHTML + "html"
    parent = node.getparent()
    return (
        parent is not None
        and parent.tag == XHTML + "head"
        and node.tag in {XHTML + name for name in ("title", "meta", "link", "style")}
        and len(node) == 0
    )


def search_slots(
    tree: Any,
) -> Iterator[tuple[list[int], Literal["text", "tail"], str]]:
    body = tree.getroot().find(XHTML + "body")
    path = element_path(body)
    counts: list[int] = []
    allowed: list[bool] = []
    for event, node in etree.iterwalk(body, events=("start", "end")):
        tag = node.tag
        if not isinstance(tag, str):
            continue
        if event == "start":
            if counts:
                counts[-1] += 1
                path.append(counts[-1])
            counts.append(0)
            if tag == XHTML + "body":
                editable = node.getparent().tag == XHTML + "html"
            else:
                editable = (
                    allowed[-1]
                    and tag.startswith(XHTML)
                    and tag[len(XHTML) :] not in EXCLUDED
                )
            allowed.append(editable)
            if editable and node.text:
                yield path, "text", node.text
        else:
            if len(allowed) > 1 and allowed[-2] and node.tail:
                yield path, "tail", node.tail
            counts.pop()
            allowed.pop()
            if counts:
                path.pop()


def element_path(node: Any) -> list[int]:
    path = []
    while node.getparent() is not None:
        path.append(
            1
            + sum(
                1
                for sibling in node.itersiblings(preceding=True)
                if isinstance(sibling.tag, str)
            )
        )
        node = node.getparent()
    return list(reversed(path))


def locate_element(tree: Any, path: list[int]) -> Any:
    node = tree.getroot()
    for index in path:
        if not 1 <= index <= maxsize:
            raise EPUBError("STALE_TARGET", "Element path no longer exists")
        child = next(islice(node.iterchildren("*"), index - 1, None), None)
        if child is None:
            raise EPUBError("STALE_TARGET", "Element path no longer exists")
        node = child
    return node


def locate(tree: Any, target: TextLocation) -> Any:
    node = locate_element(tree, target.path)
    owner = node if target.slot == "text" else node.getparent()
    if owner is None or not eligible(owner):
        raise EPUBError(
            "INVALID_TARGET", "Text slot is outside editable XHTML body content"
        )
    return node


RANGE_PARENTS = {
    XHTML + name
    for name in (
        "body",
        "section",
        "article",
        "div",
        "blockquote",
        "aside",
        "main",
        "ol",
        "ul",
        "dl",
        "li",
        "dt",
        "dd",
    )
}


def nested_range_blocks(
    container: Any, start: Any, end: Any, operation: TextRangeReplace
) -> list[Any]:
    def leaves(node: Any) -> Iterator[Any]:
        if node.tag in RANGE_CONTAINERS and all(
            child.tag in RANGE_INLINE for child in node.iterdescendants()
        ):
            yield node
        elif (
            node.tag in RANGE_PARENTS
            and not (node.text or "").strip()
            and all(not (child.tail or "").strip() for child in node)
        ):
            for child in node:
                yield from leaves(child)
        else:
            raise EPUBError("UNSUPPORTED_TARGET", "Unsupported nested text structure")

    blocks = list(leaves(container))
    if len(blocks) > 100_000:
        raise EPUBError("RESOURCE_LIMIT", "Nested text range exceeds block limit")

    def index(node: Any, slot: str) -> int:
        owner = node if slot == "text" else node.getparent()
        ancestors = {owner, *owner.iterancestors()}
        return next((i for i, block in enumerate(blocks) if block in ancestors), -1)

    first, last = index(start, operation.start.slot), index(end, operation.end.slot)
    if first < 0 or last <= first:
        raise EPUBError(
            "INVALID_TARGET", "Expected distinct ordered nested text blocks"
        )
    return blocks[first : last + 1]


def range_blocks(
    container: Any, start: Any, end: Any, operation: TextRangeReplace
) -> list[Any]:
    if operation.nested_blocks:
        if not operation.across_blocks or container.tag not in RANGE_PARENTS:
            raise EPUBError("INVALID_TARGET", "Nested range requires a block parent")
        return nested_range_blocks(container, start, end, operation)
    if not operation.across_blocks:
        if container.tag not in RANGE_CONTAINERS:
            raise EPUBError("INVALID_TARGET", "Expected an editable text container")
        return [container]
    if container.tag not in {
        XHTML + name
        for name in (
            "body",
            "section",
            "article",
            "div",
            "blockquote",
            "aside",
            "main",
            "ol",
            "ul",
            "dl",
        )
    }:
        raise EPUBError("INVALID_TARGET", "Expected a block range parent")

    def block(node: Any, slot: str) -> Any:
        owner = node if slot == "text" else node.getparent()
        while owner is not None and owner is not container:
            if owner.getparent() is container:
                return owner
            owner = owner.getparent()
        raise EPUBError("INVALID_TARGET", "Range endpoint is outside a child block")

    first = block(start, operation.start.slot)
    last = block(end, operation.end.slot)
    begin, finish = container.index(first), container.index(last)
    if finish <= begin:
        raise EPUBError("INVALID_TARGET", "Expected distinct ordered sibling blocks")
    selected = list(container)[begin : finish + 1]
    if any(child.tag not in RANGE_CONTAINERS for child in selected) or any(
        (child.tail or "").strip() for child in selected[:-1]
    ):
        raise EPUBError("UNSUPPORTED_TARGET", "Range crosses non-text block content")
    return selected


def node_markup(node: Any) -> str:
    return etree.tostring(node, encoding="unicode", with_tail=False)


def node_sha256(node: Any) -> str:
    return slot_digest(node_markup(node))


def query_nodes(
    package: Package,
    request: QueryRequest,
    reader: Callable[[str], Any] | None = None,
) -> QueryResult:
    if request.resource is None:
        raise EPUBError("INVALID_QUERY", "Node query requires a resource")
    if reader is not None:
        if request.resource not in {doc.resource for doc in package.documents()}:
            raise EPUBError(
                "INVALID_TARGET", "Resource is not a declared XHTML document"
            )
        return query_document_nodes(reader(request.resource), request)
    return query_document_nodes(
        ContentEdits(package).document(request.resource), request
    )


def query_document_nodes(tree: Any, request: QueryRequest) -> QueryResult:
    if request.resource is None:
        raise EPUBError("INVALID_QUERY", "Node query requires a resource")
    if request.xpath is not None:
        if sum(1 for _ in tree.iter()) > 100_000:
            raise EPUBError("RESOURCE_LIMIT", "XPath document exceeds element limit")
        try:
            expression = etree.XPath(
                request.xpath, namespaces={"h": XHTML[1:-1]}, regexp=False
            )
            selected = expression(tree)
        except etree.XPathError as exc:
            raise EPUBError("INVALID_QUERY", str(exc)) from exc
        if not isinstance(selected, list) or any(
            not isinstance(node, etree._Element) or not isinstance(node.tag, str)
            for node in selected
        ):
            raise EPUBError("INVALID_QUERY", "XPath must select element nodes")
        nodes = iter(selected)
    else:
        parent = (
            locate_element(tree, request.path)
            if request.path
            else tree.getroot().find(XHTML + request.node_scope)
        )
        if parent is None or not scoped_node(parent, request.node_scope):
            raise EPUBError(
                "INVALID_TARGET", "Expected a node in the selected editable scope"
            )
        nodes = (
            iter((parent,))
            if request.path
            else chain((parent,), parent.iterdescendants())
        )
    return query_node_rows(
        request.resource,
        (node for node in nodes if scoped_node(node, request.node_scope)),
        request,
    )


def query_node_rows(
    resource: str, nodes: Iterable[Any], request: QueryRequest
) -> QueryResult:
    remaining_markup = 1024 * 1024
    matches = []
    skipped = 0
    for node in nodes:
        if skipped < request.offset:
            skipped += 1
            continue
        if len(matches) == request.limit:
            return QueryResult(
                nodes=matches, next_offset=request.offset + request.limit
            )
        markup = node_markup(node)
        matches.append(
            NodeInfo(
                resource=resource,
                path=element_path(node),
                tag=node.tag,
                sha256=slot_digest(markup),
                children=len(node),
                markup=markup
                if request.include_markup
                and len(markup) <= min(100_000, remaining_markup)
                else None,
            )
        )
        if matches[-1].markup is not None:
            remaining_markup -= len(markup)
    return QueryResult(nodes=matches)


def head_fragment(markup: str) -> Any:
    root = parse_xml(markup.encode("utf-8")).getroot()
    if (
        root.getprevious() is not None
        or root.getnext() is not None
        or root.tag not in {XHTML + name for name in ("title", "meta", "link", "style")}
        or len(root)
    ):
        raise EPUBError("INVALID_NODE", "Expected one static head element")
    if any(
        key.rsplit("}", 1)[-1].lower().startswith("on")
        or key in {"http-equiv", "{http://www.w3.org/XML/1998/namespace}base"}
        for key in root.attrib
    ):
        raise EPUBError("INVALID_NODE", "Unsafe head attribute")
    if root.tag == XHTML + "link" and root.get("rel") != "stylesheet":
        raise EPUBError("INVALID_NODE", "Only stylesheet links are supported")
    if root.tag == XHTML + "style":
        from epubkit.tools.css.syntax import css

        if any(rule.type == "error" for rule in css.parse_stylesheet(root.text or "")):
            raise EPUBError("INVALID_CSS", "Invalid style element")
    return root


def parse_fragment(markup: str) -> Any:
    tree = parse_xml(markup.encode("utf-8"))
    root = tree.getroot()
    if root.getprevious() is not None or root.getnext() is not None:
        raise EPUBError("INVALID_NODE", "Expected one XHTML element")
    for node in root.iter():
        if not isinstance(node.tag, str):
            if isinstance(node, etree._Comment):
                continue
            raise EPUBError("INVALID_NODE", "Unsupported fragment node")
        if not node.tag.startswith(XHTML) or node.tag[len(XHTML) :] in EXCLUDED | {
            "html",
            "head",
            "body",
            "iframe",
            "object",
            "embed",
            "base",
        }:
            raise EPUBError("INVALID_NODE", "Unsupported fragment element")
        if any(key.rsplit("}", 1)[-1].lower().startswith("on") for key in node.attrib):
            raise EPUBError("INVALID_NODE", "Event handlers are unsupported")
    return root


def query_documents(package: Package, resource: str | None) -> list[DocumentInfo]:
    documents = package.documents()
    if resource is not None:
        documents = [doc for doc in documents if doc.resource == resource]
        if not documents:
            raise EPUBError(
                "INVALID_TARGET", "Resource is not a declared XHTML document"
            )
    return documents


def query_content(
    package: Package,
    request: QueryRequest,
    reader: Callable[[str], Any] | None = None,
) -> QueryResult:
    documents = query_documents(package, request.resource)
    if request.text is None:
        end = request.offset + request.limit
        return QueryResult(
            documents=documents[request.offset : end],
            next_offset=end if end < len(documents) else None,
        )
    parser = xml_parser()
    return query_document_matches(
        (
            (
                doc.resource,
                reader(doc.resource)
                if reader is not None
                else read_document(package, doc.resource, parser),
            )
            for doc in documents
        ),
        request,
    )


def query_document_matches(
    documents: Iterable[tuple[str, Any]], request: QueryRequest
) -> QueryResult:
    if request.text is None:
        raise EPUBError("INVALID_QUERY", "Text search requires literal text")
    matches = []
    remaining = request.offset
    needle = request.text
    width = len(needle)
    for resource, tree in documents:
        for path, slot, value in search_slots(tree):
            if remaining:
                count = value.count(needle)
                if count <= remaining:
                    remaining -= count
                    continue
            start = 0
            while remaining:
                position = value.find(needle, start)
                start = position + width
                remaining -= 1
            position = value.find(needle, start)
            if position == -1:
                continue
            if len(matches) == request.limit:
                return QueryResult(
                    matches=matches, next_offset=request.offset + request.limit
                )
            location = TextLocation(resource=resource, path=path.copy(), slot=slot)
            checksum = slot_digest(value)
            while position != -1:
                if len(matches) == request.limit:
                    return QueryResult(
                        matches=matches, next_offset=request.offset + request.limit
                    )
                start = position + width
                matches.append(
                    TextMatch(
                        target=location,
                        slot_sha256=checksum,
                        offset=position,
                        expected=needle,
                        context=value[max(0, position - 80) : start + 80],
                    )
                )
                position = value.find(needle, start)
    return QueryResult(matches=matches)


class DocumentEdits:
    def __init__(self, documents: set[str], read: Callable[[str], bytes]):
        self.documents = documents
        self.read = read
        self.trees: dict[str, Any] = {}
        self.dirty: set[str] = set()
        self.parser = xml_parser()

    def document(self, resource: str) -> Any:
        if resource not in self.documents:
            raise EPUBError(
                "INVALID_TARGET", "Resource is not a declared XHTML document"
            )
        if resource not in self.trees:
            self.trees[resource] = parse_document(self.read(resource), self.parser)
        return self.trees[resource]

    def replace(
        self,
        operation: TextReplace,
        staged: dict[int, tuple[TextLocation, str]] | None = None,
        index: int = 0,
    ) -> Change | None:
        expected_digest = operation.slot_sha256
        if not isinstance(expected_digest, str):
            prior = (
                staged.get(expected_digest.operation_index)
                if staged is not None
                else None
            )
            if prior is None or prior[0] != operation.target:
                raise EPUBError(
                    "INVALID_BINDING", "Expected an earlier text edit of the same slot"
                )
            expected_digest = prior[1]
        resource = operation.target.resource
        node = locate(self.document(resource), operation.target)
        value = getattr(node, operation.target.slot) or ""
        end = operation.offset + len(operation.expected)
        actual_digest = slot_digest(value)
        if (
            actual_digest != expected_digest
            or value[operation.offset : end] != operation.expected
        ):
            raise EPUBError(
                "STALE_TARGET",
                "Text slot digest or expected text differs",
                {
                    "actual": {
                        "slot_sha256": actual_digest,
                        "expected": value[operation.offset : end],
                    }
                },
            )
        if operation.value == operation.expected:
            if staged is not None:
                staged[index] = (operation.target, actual_digest)
            return None
        updated = value[: operation.offset] + operation.value + value[end:]
        if staged is not None:
            staged[index] = (operation.target, slot_digest(updated))
        setattr(node, operation.target.slot, updated)
        self.dirty.add(resource)
        return Change(
            field="content.text",
            before=operation.expected,
            after=operation.value,
            resource=resource,
            target=operation.target,
            offset=operation.offset,
        )

    def replace_range(self, operation: TextRangeReplace) -> Change | None:
        resource = operation.resource
        if operation.start.resource != resource or operation.end.resource != resource:
            raise EPUBError("INVALID_TARGET", "Text range must stay in one document")
        tree = self.document(resource)
        container = locate_element(tree, operation.container_path)
        if not eligible(container):
            raise EPUBError("INVALID_TARGET", "Expected an editable text container")
        if node_sha256(container) != operation.expected_sha256:
            raise EPUBError(
                "STALE_TARGET",
                "Text container digest differs",
                {"actual": {"expected_sha256": node_sha256(container)}},
            )
        start = locate(tree, operation.start)
        end = locate(tree, operation.end)
        blocks = range_blocks(container, start, end, operation)
        if any(
            not isinstance(node.tag, str) or node.tag not in RANGE_INLINE
            for block in blocks
            for node in block.iterdescendants()
        ):
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Text container includes non-inline content"
            )
        parts: list[tuple[Any, Literal["text", "tail"], str, int]] = []
        for index, block in enumerate(blocks):
            for event, node in etree.iterwalk(block, events=("start", "end")):
                if event == "start" and node.text:
                    parts.append((node, "text", node.text, index))
                elif event == "end" and node is not block and node.tail:
                    parts.append((node, "tail", node.tail, index))
        first = next(
            (
                i
                for i, (node, slot, _, _) in enumerate(parts)
                if node is start and slot == operation.start.slot
            ),
            -1,
        )
        last = next(
            (
                i
                for i, (node, slot, _, _) in enumerate(parts)
                if node is end and slot == operation.end.slot
            ),
            -1,
        )
        if (
            first < 0
            or last < first
            or operation.start_offset >= len(parts[first][2])
            or operation.end_offset > len(parts[last][2])
            or (first == last and operation.start_offset >= operation.end_offset)
        ):
            raise EPUBError("INVALID_TARGET", "Text range boundaries are invalid")
        selected = parts[first : last + 1]
        fragments = []
        previous_block = selected[0][3]
        for index, (_, _, value, block_index) in enumerate(selected):
            if block_index != previous_block:
                fragments.append("\n" * (block_index - previous_block))
                previous_block = block_index
            begin = operation.start_offset if index == 0 else 0
            finish = operation.end_offset if index == len(selected) - 1 else len(value)
            fragments.append(value[begin:finish])
        actual = "".join(fragments)
        if actual != operation.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Text range expected value differs",
                {"actual": {"expected": actual}},
            )
        if operation.value == actual:
            return None
        for index, (node, slot, value, _) in enumerate(selected):
            prefix = value[: operation.start_offset] if index == 0 else ""
            suffix = value[operation.end_offset :] if index == len(selected) - 1 else ""
            replacement = operation.value if index == 0 else ""
            setattr(node, slot, prefix + replacement + suffix)
        self.dirty.add(resource)
        return Change(
            field="content.text_range",
            before=actual,
            after=operation.value,
            resource=resource,
            target=operation.start,
            offset=operation.start_offset,
        )

    def edit_attribute(self, operation: AttributeEdit) -> Change | None:
        node = locate_element(self.document(operation.resource), operation.path)
        if (
            not scoped_node(node, operation.scope)
            or node_sha256(node) != operation.expected_sha256
        ):
            raise EPUBError(
                "STALE_TARGET",
                "Node digest differs or node is ineligible",
                {"actual": {"expected_sha256": node_sha256(node)}},
            )
        allowed = {
            "class",
            "lang",
            "{http://www.w3.org/XML/1998/namespace}lang",
            "dir",
            "title",
            "alt",
            "role",
            "style",
            "{http://www.idpf.org/2007/ops}type",
            "aria-label",
            "aria-hidden",
            "aria-labelledby",
            "aria-describedby",
            "aria-details",
            "aria-controls",
            "aria-owns",
            "aria-flowto",
            "aria-activedescendant",
            "aria-errormessage",
            "aria-level",
            "aria-expanded",
            "aria-current",
            "aria-description",
            "aria-roledescription",
        }
        if node.tag in {XHTML + "a", XHTML + "link"}:
            allowed.add("href")
        if node.tag == XHTML + "img":
            allowed.update({"src", "width", "height"})
        if node.tag in {XHTML + "td", XHTML + "th"}:
            allowed.update({"headers", "rowspan", "colspan"})
        if node.tag == XHTML + "th":
            allowed.add("scope")
        if node.tag == XHTML + "label":
            allowed.add("for")
        if operation.name not in allowed:
            raise EPUBError(
                "UNSUPPORTED_TARGET",
                "Attribute requires a specialized or explicit node operation",
            )
        if node.get(operation.name) != operation.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Attribute differs from expectation",
                {"actual": {"expected": node.get(operation.name)}},
            )
        if operation.expected == operation.value:
            return None
        if operation.name == "style" and operation.value is not None:
            from epubkit.tools.css.syntax import parse_declarations, valid_tokens

            declarations = parse_declarations(operation.value)
            if any(
                item.type not in {"declaration", "comment", "whitespace"}
                or (item.type == "declaration" and not valid_tokens(item.value))
                for item in declarations
            ):
                raise EPUBError("INVALID_CSS", "Invalid inline style declaration list")
        if operation.value is None:
            del node.attrib[operation.name]
        else:
            node.set(operation.name, operation.value)
        self.dirty.add(operation.resource)
        return Change(
            field=operation.operation,
            before=operation.expected,
            after=operation.value,
            resource=operation.resource,
            path=operation.path,
        )

    def transfer(self, operation: NodeTransfer) -> Change:
        tree = self.document(operation.resource)
        node = locate_element(tree, operation.path)
        destination = locate_element(tree, operation.parent_path)
        if (
            not eligible(node)
            or not eligible(destination)
            or node.tag == XHTML + "body"
            or node_sha256(node) != operation.expected_sha256
            or node_sha256(destination) != operation.parent_sha256
        ):
            raise EPUBError(
                "STALE_TARGET", "Node transfer digest differs or target is ineligible"
            )
        if (
            node is destination
            or node in destination.iterancestors()
            or operation.position > len(destination)
        ):
            raise EPUBError("INVALID_NODE", "Invalid transfer destination")
        position = operation.position
        if operation.operation == "content.node_copy":
            if node.xpath(".//@id | .//@xml:id"):
                raise EPUBError(
                    "DUPLICATE_ID", "Copying identified nodes requires explicit new IDs"
                )
            moved = deepcopy(node)
        else:
            parent = node.getparent()
            if parent is destination and parent.index(node) < position:
                position -= 1
            detach_node(node)
            moved = node
        moved.tail = None
        destination.insert(position, moved)
        self.dirty.add(operation.resource)
        return Change(
            field=operation.operation,
            before=operation.expected_sha256,
            after=node_sha256(moved),
            resource=operation.resource,
            path=element_path(moved),
        )

    def edit_node(self, operation: NodeEdit) -> Change | None:
        tree = self.document(operation.resource)
        node = locate_element(tree, operation.path)
        if not scoped_node(node, operation.scope):
            raise EPUBError("STALE_TARGET", "Node is ineligible or digest differs")
        before = node_markup(node)
        before_digest = slot_digest(before)
        if before_digest != operation.expected_sha256:
            raise EPUBError(
                "STALE_TARGET",
                "Node digest differs",
                {"actual": {"expected_sha256": before_digest}},
            )
        parent = node.getparent()
        parse = head_fragment if operation.scope == "head" else parse_fragment
        if operation.operation == "content.node_add":
            if (
                operation.markup is None
                or (operation.scope == "head" and node.tag != XHTML + "head")
                or operation.position is None
                or operation.position > len(node)
            ):
                raise EPUBError(
                    "INVALID_NODE", "Insertion requires markup and child position"
                )
            fragment = parse(operation.markup)
            node.insert(operation.position, fragment)
            after = node_markup(node)
        else:
            if (
                node.tag in {XHTML + "body", XHTML + "head"}
                or operation.position is not None
            ):
                raise EPUBError(
                    "INVALID_NODE",
                    "Cannot replace or remove body/head or specify position",
                )
            if operation.operation == "content.node_replace":
                if operation.markup is None:
                    raise EPUBError("INVALID_NODE", "Replacement requires markup")
                fragment = parse(operation.markup)
                fragment.tail = node.tail
                parent.replace(node, fragment)
                after = node_markup(fragment)
            else:
                if operation.markup is not None:
                    raise EPUBError("INVALID_NODE", "Removal cannot specify markup")
                detach_node(node)
                after = None
        ids = tree.xpath("//@id | //@xml:id")
        if len(ids) != len(set(ids)):
            raise EPUBError("DUPLICATE_ID", "Node edit introduces duplicate IDs")
        if before == after:
            return None
        self.dirty.add(operation.resource)
        return Change(
            field=operation.operation,
            before=before_digest,
            after=slot_digest(after) if after is not None else None,
            resource=operation.resource,
            path=operation.path,
        )

    def flush(self, overlay: dict[str, bytes], *, release: bool = False) -> None:
        if release:
            for resource in self.trees.keys() - self.dirty:
                del self.trees[resource]
        for resource in self.dirty:
            tree = self.trees.pop(resource) if release else self.trees[resource]
            overlay[resource] = xml_bytes(tree)
        if release:
            self.dirty.clear()


class ContentEdits(DocumentEdits):
    def __init__(self, package: Package):
        self.package = package
        super().__init__(
            {doc.resource for doc in package.documents()},
            lambda resource: read_xml(package.archive, resource),
        )
