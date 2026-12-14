import hashlib
from collections.abc import Callable, Iterable, Iterator
from copy import deepcopy
from functools import cached_property
from itertools import chain, islice
from sys import maxsize
from typing import Any, Literal

from epubkit import models
from epubkit.book import package as opf
from epubkit.book.archive import read_xml
from epubkit.book.package import Package, etree
from epubkit.models import Change, EPUBError, QueryRequest, QueryResult
from epubkit.models.base import name_set, reject_if, require_target_digest
from epubkit.models.query import page_items, page_slice, select_resource

XHTML = "{http://www.w3.org/1999/xhtml}"
EDITABLE_ATTRIBUTES = opf.ARIA_IDREF_ATTRIBUTES | name_set(
    "class lang {http://www.w3.org/XML/1998/namespace}lang dir title alt role style "
    "{http://www.idpf.org/2007/ops}type aria-label aria-hidden aria-level aria-expanded "
    "aria-current aria-description aria-roledescription"
)
ELEMENT_ATTRIBUTES = frozendict(
    {
        XHTML + "a": ("href",),
        XHTML + "link": ("href",),
        XHTML + "img": ("src", "width", "height"),
        XHTML + "td": ("headers", "rowspan", "colspan"),
        XHTML + "th": ("headers", "rowspan", "colspan", "scope"),
        XHTML + "label": ("for",),
    }
)
EXCLUDED = name_set("script style textarea template noscript")
UNSUPPORTED_FRAGMENT = EXCLUDED | name_set("html head body iframe object embed base")


def xhtml_tags(names: str) -> set[str]:
    return {XHTML + name for name in names.split()}


HEAD_CHILDREN = xhtml_tags("title meta link style")
RANGE_CONTAINERS = xhtml_tags("p h1 h2 h3 h4 h5 h6 li dt dd div blockquote")
RANGE_INLINE = xhtml_tags(
    "span em strong b i u s sub sup small mark abbr cite q code kbd samp var time bdi bdo a del ins"
)


def slot_digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def read_document(package: Package, resource: str, parser: Any = None) -> Any:
    try:
        return parse_document(read_xml(package.archive, resource), parser)
    except EPUBError as exc:
        exc.details = {"resource": resource, **(exc.details or {})}
        raise


def parse_document(data: bytes, parser: Any = None) -> Any:
    tree = opf.parse_xml(data, xhtml=True, parser=parser)
    if tree.getroot().tag != XHTML + "html" or len(tree.getroot().findall(XHTML + "body")) != 1:
        raise EPUBError("INVALID_XHTML", "Expected XHTML html and one body")
    return tree


def editable_child(node: Any) -> bool:
    tag = node.tag
    if tag == XHTML + "body":
        return node.getparent() is not None and node.getparent().tag == XHTML + "html"
    return isinstance(tag, str) and tag.startswith(XHTML) and tag[len(XHTML) :] not in EXCLUDED


def eligible(node: Any) -> bool:
    for ancestor in chain((node,), node.iterancestors()):
        if not editable_child(ancestor):
            return False
        if ancestor.tag == XHTML + "body":
            return True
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
        and node.tag in HEAD_CHILDREN
        and len(node) == 0
    )


def search_slots(tree: Any) -> Iterator[tuple[list[int], Literal["text", "tail"], str]]:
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
            editable = (tag == XHTML + "body" or allowed[-1]) and editable_child(node)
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
        path.append(1 + sum(1 for _ in node.itersiblings("*", preceding=True)))
        node = node.getparent()
    path.reverse()
    return path


def locate_element(tree: Any, path: list[int]) -> Any:
    node = tree.getroot()
    for index in path:
        reject_if(not 1 <= index <= maxsize, "STALE_TARGET", "Element path no longer exists")
        child = next(islice(node.iterchildren("*"), index - 1, None), None)
        if child is None:
            raise EPUBError("STALE_TARGET", "Element path no longer exists")
        node = child
    return node


def locate(tree: Any, target: models.TextLocation) -> Any:
    node = locate_element(tree, target.path)
    owner = node if target.slot == "text" else node.getparent()
    if owner is None or not eligible(owner):
        raise EPUBError("INVALID_TARGET", "Text slot is outside editable XHTML body content")
    return node


BLOCK_PARENTS = xhtml_tags("body section article div blockquote aside main ol ul dl")
RANGE_PARENTS = BLOCK_PARENTS | xhtml_tags("li dt dd")


def nested_range_blocks(
    container: Any, start: Any, end: Any, op: models.TextRangeReplace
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
    reject_if(len(blocks) > 100_000, "RESOURCE_LIMIT", "Nested text range exceeds block limit")

    def index(node: Any, slot: str) -> int:
        owner = node if slot == "text" else node.getparent()
        ancestors = {owner, *owner.iterancestors()}
        return next((i for i, block in enumerate(blocks) if block in ancestors), -1)

    first, last = index(start, op.start.slot), index(end, op.end.slot)
    if first < 0 or last <= first:
        raise EPUBError("INVALID_TARGET", "Expected distinct ordered nested text blocks")
    return blocks[first : last + 1]


def range_blocks(container: Any, start: Any, end: Any, op: models.TextRangeReplace) -> list[Any]:
    if op.nested_blocks:
        if not op.across_blocks or container.tag not in RANGE_PARENTS:
            raise EPUBError("INVALID_TARGET", "Nested range requires a block parent")
        return nested_range_blocks(container, start, end, op)
    if not op.across_blocks:
        if container.tag not in RANGE_CONTAINERS:
            raise EPUBError("INVALID_TARGET", "Expected an editable text container")
        return [container]
    reject_if(container.tag not in BLOCK_PARENTS, "INVALID_TARGET", "Expected a block range parent")

    def block(node: Any, slot: str) -> Any:
        owner = node if slot == "text" else node.getparent()
        while owner is not None and owner is not container:
            if owner.getparent() is container:
                return owner
            owner = owner.getparent()
        raise EPUBError("INVALID_TARGET", "Range endpoint is outside a child block")

    first = block(start, op.start.slot)
    last = block(end, op.end.slot)
    begin, finish = container.index(first), container.index(last)
    reject_if(finish <= begin, "INVALID_TARGET", "Expected distinct ordered sibling blocks")
    selected = container[begin : finish + 1]
    if any(child.tag not in RANGE_CONTAINERS for child in selected) or any(
        (child.tail or "").strip() for child in selected[:-1]
    ):
        raise EPUBError("UNSUPPORTED_TARGET", "Range crosses non-text block content")
    return selected


def node_markup(node: Any) -> str:
    return etree.tostring(node, encoding="unicode", with_tail=False)


def node_sha256(node: Any) -> str:
    return hashlib.sha256(etree.tostring(node, encoding="UTF-8", with_tail=False)).hexdigest()


def unique_ids(tree: Any, message: str) -> set[str]:
    ids = tree.xpath("//@id | //@xml:id", smart_strings=False)
    known = set(ids)
    reject_if(len(known) != len(ids), "DUPLICATE_ID", message)
    return known


def edit_markup(
    tree: Any,
    node: Any,
    op: models.NodeEdit | models.MetadataNodeEdit,
    resource: str,
    fragment: Any,
) -> Change | None:
    if op.position is not None:
        node.insert(op.position, fragment)
        after = node_sha256(node)
    elif fragment is not None:
        fragment.tail = node.tail
        node.getparent().replace(node, fragment)
        after = node_sha256(fragment)
    else:
        opf.detach_node(node)
        after = None
    kind = "Metadata" if isinstance(op, models.MetadataNodeEdit) else "Node"
    unique_ids(tree, f"{kind} edit introduces duplicate IDs")
    if op.expected_sha256 == after:
        return None
    return Change.at(op.operation, resource, op.expected_sha256, after, path=op.path)


def transfer_nodes(
    first: Any, second: Any, op: models.NodeTransfer | models.NodeMoveBetween
) -> tuple[Any, Any]:
    node = locate_element(first, op.path)
    parent = locate_element(second, op.parent_path)
    cross_document = isinstance(op, models.NodeMoveBetween)
    valid = eligible(node) and eligible(parent) and node.tag != XHTML + "body"
    if valid or cross_document:
        digest, parent_digest = node_sha256(node), node_sha256(parent)
        valid = valid and digest == op.expected_sha256 and parent_digest == op.parent_sha256
        if cross_document and not valid:
            raise EPUBError(
                "STALE_TARGET",
                "Node or destination digest differs",
                {"actual": {"expected_sha256": digest, "parent_sha256": parent_digest}},
            )
    reject_if(not valid, "STALE_TARGET", "Node transfer digest differs or target is ineligible")
    if op.position > len(parent) or (
        not cross_document and (node is parent or node in parent.iterancestors())
    ):
        raise EPUBError(
            "INVALID_NODE",
            "Invalid transfer position" if cross_document else "Invalid transfer destination",
        )
    if cross_document and not all(map(editable_child, node.iterdescendants())):
        raise EPUBError("UNSUPPORTED_TARGET", "Transferred subtree contains unsupported markup")
    return node, parent


def query_document_nodes(tree: Any, request: QueryRequest) -> QueryResult:
    if request.resource is None:
        raise EPUBError("INVALID_QUERY", "Node query requires a resource")
    if request.xpath is not None:
        if sum(1 for _ in tree.iter()) > 100_000:
            raise EPUBError("RESOURCE_LIMIT", "XPath document exceeds element limit")
        try:
            expression = etree.XPath(request.xpath, namespaces={"h": XHTML[1:-1]}, regexp=False)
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
            raise EPUBError("INVALID_TARGET", "Expected a node in the selected editable scope")
        nodes = iter((parent,)) if request.path else chain((parent,), parent.iterdescendants())
    return query_node_rows(
        request.resource, (node for node in nodes if scoped_node(node, request.node_scope)), request
    )


def query_node_rows(resource: str, nodes: Iterable[Any], request: QueryRequest) -> QueryResult:
    remaining_markup = 1024 * 1024

    def project(node: Any) -> models.NodeInfo:
        nonlocal remaining_markup
        markup = node_markup(node) if request.include_markup and remaining_markup else None
        info = models.NodeInfo(
            resource=resource,
            path=element_path(node),
            tag=node.tag,
            sha256=slot_digest(markup) if markup is not None else node_sha256(node),
            children=len(node),
            markup=markup
            if markup is not None and len(markup) <= min(100_000, remaining_markup)
            else None,
        )
        if info.markup is not None:
            remaining_markup -= len(info.markup)
        return info

    matches, next_offset = page_items(nodes, request, project)
    return QueryResult(nodes=matches, next_offset=next_offset)


def head_fragment(markup: str) -> Any:
    root = opf.parse_xml(markup.encode("utf-8")).getroot()
    if (
        root.getprevious() is not None
        or root.getnext() is not None
        or root.tag not in HEAD_CHILDREN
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
    tree = opf.parse_xml(markup.encode("utf-8"))
    root = tree.getroot()
    if root.getprevious() is not None or root.getnext() is not None:
        raise EPUBError("INVALID_NODE", "Expected one XHTML element")
    for node in root.iter():
        if not isinstance(node.tag, str):
            if isinstance(node, etree._Comment):
                continue
            raise EPUBError("INVALID_NODE", "Unsupported fragment node")
        if not node.tag.startswith(XHTML) or node.tag[len(XHTML) :] in UNSUPPORTED_FRAGMENT:
            raise EPUBError("INVALID_NODE", "Unsupported fragment element")
        if any(key.rsplit("}", 1)[-1].lower().startswith("on") for key in node.attrib):
            raise EPUBError("INVALID_NODE", "Event handlers are unsupported")
    return root


class DocumentReader:
    def __init__(self, package: Package, requests: list[QueryRequest] | None) -> None:
        self.package = package
        self.last = {
            query.resource: index
            for index, query in enumerate(requests or ())
            if query.kind in ("nodes", "selector", "style_inventory")
            or (query.kind == "rules" and query.path is not None)
            or (query.kind == "content" and query.text is not None)
        }
        self.index = 0
        self.small: dict[str, Any] = {}
        self.large: dict[str, Any] = {}

    @cached_property
    def documents(self) -> list[models.DocumentInfo]:
        return self.package.documents()

    @cached_property
    def paths(self) -> set[str]:
        return {row.resource for row in self.documents}

    @cached_property
    def parser(self) -> Any:
        return opf.xml_parser()

    def select(self, resource: str | None) -> list[models.DocumentInfo]:
        return select_resource(
            self.documents, resource, "Resource is not a declared XHTML document"
        )

    def __call__(self, resource: str) -> Any:
        small = self.package.archive.getinfo(resource).file_size <= 2 * 1024**2
        cache, limit = (self.small, 4) if small else (self.large, 1)
        tree = cache.pop(resource, None)
        reuse = self.index < max(self.last.get(resource, -1), self.last.get(None, -1))
        if tree is None:
            if reuse and len(cache) == limit:
                del cache[next(iter(cache))]
            tree = read_document(self.package, resource, self.parser)
        if reuse:
            cache[resource] = tree
        return tree

    def query(self, request: QueryRequest) -> QueryResult:
        documents = self.select(request.resource)
        if request.kind == "nodes":
            assert request.resource is not None
            return query_document_nodes(self(request.resource), request)
        if request.text is None:
            page, following = page_slice(documents, request)
            return QueryResult(documents=[doc.model_copy() for doc in page], next_offset=following)
        return query_document_matches(
            ((doc.resource, self(doc.resource)) for doc in documents), request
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
                return QueryResult(matches=matches, next_offset=request.offset + request.limit)
            location = models.TextLocation(resource=resource, path=path.copy(), slot=slot)
            checksum = slot_digest(value)
            while position != -1:
                if len(matches) == request.limit:
                    return QueryResult(matches=matches, next_offset=request.offset + request.limit)
                start = position + width
                matches.append(
                    models.TextMatch(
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
        self.parser = opf.xml_parser()

    def document(self, resource: str) -> Any:
        if resource not in self.documents:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared XHTML document")
        if resource not in self.trees:
            self.trees[resource] = parse_document(self.read(resource), self.parser)
        return self.trees[resource]

    def replace(
        self,
        op: models.TextReplace,
        staged: dict[int, tuple[models.TextLocation, str]] | None = None,
        index: int = 0,
    ) -> Change | None:
        expected_digest = op.slot_sha256
        if not isinstance(expected_digest, str):
            prior = staged.get(expected_digest.operation_index) if staged is not None else None
            if prior is None or prior[0] != op.target:
                raise EPUBError("INVALID_BINDING", "Expected an earlier text edit of the same slot")
            expected_digest = prior[1]
        resource = op.target.resource
        node = locate(self.document(resource), op.target)
        value = getattr(node, op.target.slot) or ""
        end = op.offset + len(op.expected)
        actual_digest = slot_digest(value)
        if actual_digest != expected_digest or value[op.offset : end] != op.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Text slot digest or expected text differs",
                {"actual": {"slot_sha256": actual_digest, "expected": value[op.offset : end]}},
            )
        if op.value == op.expected:
            if staged is not None:
                staged[index] = (op.target, actual_digest)
            return None
        updated = value[: op.offset] + op.value + value[end:]
        if staged is not None:
            staged[index] = (op.target, slot_digest(updated))
        setattr(node, op.target.slot, updated)
        return self.text_change("content.text", op.target, op.offset, op.expected, op.value)

    def text_change(
        self, field: str, target: models.TextLocation, offset: int, before: str, after: str
    ) -> Change:
        self.dirty.add(target.resource)
        return Change(
            field=field,
            resource=target.resource,
            before=before,
            after=after,
            target=target,
            offset=offset,
        )

    def replace_range(self, op: models.TextRangeReplace) -> Change | None:
        resource = op.resource
        if op.start.resource != resource or op.end.resource != resource:
            raise EPUBError("INVALID_TARGET", "Text range must stay in one document")
        tree = self.document(resource)
        container = locate_element(tree, op.container_path)
        reject_if(not eligible(container), "INVALID_TARGET", "Expected an editable text container")
        require_target_digest(
            node_sha256(container), op.expected_sha256, "Text container digest differs"
        )
        start = locate(tree, op.start)
        end = locate(tree, op.end)
        blocks = range_blocks(container, start, end, op)
        if any(
            not isinstance(node.tag, str) or node.tag not in RANGE_INLINE
            for block in blocks
            for node in block.iterdescendants()
        ):
            raise EPUBError("UNSUPPORTED_TARGET", "Text container includes non-inline content")
        parts: list[tuple[Any, Literal["text", "tail"], str, int]] = []
        for index, block in enumerate(blocks):
            for event, node in etree.iterwalk(block, events=("start", "end")):
                if event == "start" and node.text:
                    parts.append((node, "text", node.text, index))
                elif event == "end" and node is not block and node.tail:
                    parts.append((node, "tail", node.tail, index))

        def boundary(target: Any, slot: str) -> int:
            for i, (node, kind, _, _) in enumerate(parts):
                if node is target and kind == slot:
                    return i
            return -1

        first, last = boundary(start, op.start.slot), boundary(end, op.end.slot)
        if (
            first < 0
            or last < first
            or op.start_offset >= len(parts[first][2])
            or op.end_offset > len(parts[last][2])
            or (first == last and op.start_offset >= op.end_offset)
        ):
            raise EPUBError("INVALID_TARGET", "Text range boundaries are invalid")
        selected = parts[first : last + 1]
        fragments = []
        previous_block = selected[0][3]
        for index, (_, _, value, block_index) in enumerate(selected):
            if block_index != previous_block:
                fragments.append("\n" * (block_index - previous_block))
                previous_block = block_index
            begin = op.start_offset if index == 0 else 0
            finish = op.end_offset if index == len(selected) - 1 else len(value)
            fragments.append(value[begin:finish])
        actual = "".join(fragments)
        if actual != op.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Text range expected value differs",
                {"actual": {"expected": actual}},
            )
        if op.value == actual:
            return None
        for index, (node, slot, value, _) in enumerate(selected):
            prefix = value[: op.start_offset] if index == 0 else ""
            suffix = value[op.end_offset :] if index == len(selected) - 1 else ""
            replacement = op.value if index == 0 else ""
            setattr(node, slot, prefix + replacement + suffix)
        return self.text_change("content.text_range", op.start, op.start_offset, actual, op.value)

    def checked_node(
        self, op: models.NodeEdit | models.AttributeEdit | models.InlineDeclarationEdit
    ) -> Any:
        node = locate_element(self.document(op.resource), op.path)
        scope = "body" if isinstance(op, models.InlineDeclarationEdit) else op.scope
        digest = node_sha256(node)
        if not scoped_node(node, scope) or digest != op.expected_sha256:
            raise EPUBError(
                "STALE_TARGET",
                "Node digest differs or node is ineligible",
                {"actual": {"expected_sha256": digest}},
            )
        return node

    def write_attribute(
        self, node: Any, op: models.AttributeEdit | models.InlineDeclarationEdit, value: str | None
    ) -> Change | None:
        inline = isinstance(op, models.InlineDeclarationEdit)
        name = "style" if inline else op.name
        before = node.get(name)
        if not inline and before != op.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Attribute differs from expectation",
                {"actual": {"expected": before}},
            )
        if before == value:
            return None
        if not inline and name == "style" and value is not None:
            from epubkit.tools.css.syntax import parse_declarations, validate_declarations

            validate_declarations(
                parse_declarations(value), "Invalid inline style declaration list"
            )
        if value is None:
            del node.attrib[name]
        else:
            node.set(name, value)
        self.dirty.add(op.resource)
        return Change(
            field=op.operation,
            resource=op.resource,
            before=before,
            after=value,
            path=op.path,
            declaration=op.index if inline else None,
        )

    def edit_attribute(self, op: models.AttributeEdit) -> Change | None:
        node = self.checked_node(op)
        if op.name not in EDITABLE_ATTRIBUTES and op.name not in ELEMENT_ATTRIBUTES.get(
            node.tag, ()
        ):
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Attribute requires a specialized or explicit node operation"
            )
        return self.write_attribute(node, op, op.value)

    def transfer(self, op: models.NodeTransfer) -> Change:
        tree = self.document(op.resource)
        node, destination = transfer_nodes(tree, tree, op)
        return self.insert_transfer(node, destination, op)

    def insert_transfer(
        self, node: Any, parent: Any, op: models.NodeTransfer | models.NodeMoveBetween
    ) -> Change:
        target = op.destination if isinstance(op, models.NodeMoveBetween) else op.resource
        position = op.position
        if op.operation in {"content.node_copy", "content.node_copy_between"}:
            if target == op.resource and node.xpath(".//@id | .//@xml:id"):
                raise EPUBError(
                    "DUPLICATE_ID", "Copying identified nodes requires explicit new IDs"
                )
            if (
                target != op.resource
                and node.nsmap == parent.nsmap == {None: XHTML[1:-1]}
                and op.resource not in self.dirty
            ):
                del self.trees[op.resource]
            else:
                node = deepcopy(node)
            node.tail = None
        else:
            if node.getparent() is parent and parent.index(node) < position:
                position -= 1
            opf.detach_node(node)
            self.dirty.add(op.resource)
        parent.insert(position, node)
        self.dirty.add(target)
        return Change.at(
            op.operation, target, op.expected_sha256, node_sha256(node), path=element_path(node)
        )

    def edit_node(self, op: models.NodeEdit) -> Change | None:
        node = self.checked_node(op)
        if op.position is not None:
            if op.position > len(node) or (op.scope == "head" and node.tag != XHTML + "head"):
                raise EPUBError("INVALID_NODE", "Invalid child insertion position or parent")
        elif node.tag in {XHTML + "body", XHTML + "head"}:
            raise EPUBError("INVALID_NODE", "Cannot replace or remove body/head")
        parse = head_fragment if op.scope == "head" else parse_fragment
        fragment = parse(op.markup) if op.markup is not None else None
        change = edit_markup(self.trees[op.resource], node, op, op.resource, fragment)
        if change is not None:
            self.dirty.add(op.resource)
        return change

    def flush(self, overlay: dict[str, bytes], *, release: bool = False) -> None:
        if release:
            for resource in self.trees.keys() - self.dirty:
                del self.trees[resource]
        for resource in self.dirty:
            tree = self.trees.pop(resource) if release else self.trees[resource]
            overlay[resource] = opf.xml_bytes(tree)
        if release:
            self.dirty.clear()


class ContentEdits(DocumentEdits):
    def __init__(self, package: Package):
        self.package = package
        super().__init__(
            package.document_paths(), lambda resource: read_xml(package.archive, resource)
        )
