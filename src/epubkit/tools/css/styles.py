import hashlib
from collections.abc import Iterable, Iterator
from typing import Any

lazy import cssselect2

from epubkit import models
from epubkit.book.archive import MAX_XML_BYTES, read_xml
from epubkit.book.package import Package
from epubkit.models import Change, EPUBError, QueryRequest, QueryResult
from epubkit.models.base import name_set, reject_if, require_target_digest
from epubkit.models.edit import RuleListEdit, StyleEdit
from epubkit.models.query import page_items, page_slice
from epubkit.tools.content import document
from epubkit.tools.content.document import XHTML
from epubkit.tools.css import syntax
from epubkit.tools.css.syntax import css


def stylesheet_paths(package: Package) -> set[str]:
    return package.resource_paths({"text/css"})


DECLARATION_RULES = {"font-face", "page", "counter-style"}


def declaration_rule(rule: Any) -> bool:
    return rule.type == "qualified-rule" or (
        rule.type == "at-rule"
        and rule.lower_at_keyword in DECLARATION_RULES
        and rule.content is not None
    )


def valid_rule(rule: Any, depth: int = 0) -> bool:
    if depth > 32:
        return False
    if declaration_rule(rule):
        return (rule.type != "qualified-rule" or bool(css.serialize(rule.prelude).strip())) and all(
            item.type in {"comment", "whitespace"}
            or (item.type == "declaration" and syntax.valid_tokens(item.value))
            for item in syntax.parse_declarations(rule.content)
        )
    if syntax.grouping_rule(rule, syntax.GROUP_RULES):
        return all(
            child.type in {"whitespace", "comment"} or valid_rule(child, depth + 1)
            for child in syntax.parse_rules(rule.content)
        )
    return False


def nested_rules(
    rules: list[Any], path: list[int]
) -> tuple[list[Any], list[tuple[Any, list[Any]]]]:
    parents = []
    for index in path:
        reject_if(index >= len(rules), "STALE_TARGET", "Nested CSS rule path differs")
        rule = rules[index]
        if not syntax.grouping_rule(rule, syntax.GROUP_RULES):
            raise EPUBError("UNSUPPORTED_CSS", "Expected supported grouping rule")
        rules = syntax.parse_rules(rule.content)
        if any(child.type == "error" for child in rules):
            raise EPUBError("INVALID_CSS", "Nested CSS contains parse errors")
        parents.append((rule, rules))
    return rules, parents


SCALAR_PROPERTIES = name_set(
    "color background-color font-family font-size font-style font-weight line-height "
    "letter-spacing word-spacing text-align text-indent margin margin-top "
    "margin-bottom margin-left margin-right padding padding-top padding-bottom "
    "padding-left padding-right"
)


def scalar_declaration(item: Any) -> bool:
    return (
        item.type == "declaration"
        and item.lower_name in SCALAR_PROPERTIES
        and scalar_value(item.value, color=item.lower_name in {"color", "background-color"})
    )


def scalar_value(tokens: list[Any], *, color: bool, depth: int = 0) -> bool:
    if depth > 32:
        return False
    return all(
        token.type
        in {"whitespace", "comment", "ident", "number", "dimension", "percentage", "hash", "string"}
        or (token.type == "literal" and (token.value == "," or (color and token.value == "/")))
        or (
            color
            and token.type == "function"
            and token.lower_name in {"rgb", "rgba", "hsl", "hsla", "var"}
            and scalar_value(token.arguments, color=True, depth=depth + 1)
        )
        for token in tokens
    )


def reference_free_replacement(previous: Any, replacement: Any) -> bool:
    return (
        previous.lower_name == replacement.lower_name
        and scalar_declaration(previous)
        and scalar_declaration(replacement)
    )


def single_declaration(source: str, *, inline: bool = False) -> Any:
    parsed = syntax.parse_declarations(source, skip_whitespace=True, skip_comments=True)
    if (
        len(parsed) != 1
        or parsed[0].type != "declaration"
        or (not syntax.value_text(parsed[0]) and (inline or not parsed[0].name.startswith("--")))
        or not syntax.valid_tokens(parsed[0].value)
    ):
        raise EPUBError(
            "INVALID_CSS",
            "Expected one inline declaration" if inline else "Expected one declaration",
        )
    return parsed[0]


def edit_css_items(items: list[Any], op: StyleEdit) -> bool:
    index = op.index
    rule = isinstance(op, models.RuleEdit)
    adding = op.operation.endswith("_add")
    if adding:
        reject_if(index > len(items), "INVALID_CSS", "Insertion index exceeds CSS list")
    elif index >= len(items) or not (
        valid_rule(items[index]) if rule else items[index].type == "declaration"
    ):
        raise EPUBError(
            "INVALID_CSS",
            "Expected an existing CSS rule" if rule else "Expected existing declaration",
        )
    if op.css is None or op.operation.endswith("_remove"):
        op.check_fields()
        items.pop(index)
        return False
    if rule:
        new = css.parse_one_rule(op.css)
        if not valid_rule(new):
            raise EPUBError("UNSUPPORTED_CSS", "Expected supported declaration or grouping rule")
    else:
        new = single_declaration(op.css, inline=isinstance(op, models.InlineDeclarationEdit))
    if adding:
        items.insert(index, new)
        return False
    previous = items[index]
    items[index] = new
    return isinstance(op, models.DeclarationEdit) and reference_free_replacement(previous, new)


def edit_rules(top: list[Any], op: RuleListEdit) -> bool:
    rules, parents = nested_rules(top, op.parent_path)
    if isinstance(op, models.RuleEdit):
        reference_free = edit_css_items(rules, op)
    else:
        if op.rule >= len(rules) or not declaration_rule(rules[op.rule]):
            raise EPUBError("INVALID_CSS", "Expected existing declaration rule")
        rule = rules[op.rule]
        declarations = syntax.parse_declarations(rule.content)
        if any(item.type not in {"declaration", "comment", "whitespace"} for item in declarations):
            raise EPUBError("INVALID_CSS", "Unsupported declaration list")
        reference_free = edit_css_items(declarations, op)
        syntax.replace_rule_content(rule, declarations)
    for parent, children in reversed(parents):
        syntax.replace_rule_content(parent, children)
    return reference_free


class StylesheetData:
    def __init__(self, resource: str, data: bytes):
        self.resource = resource
        self.rules, encoding = css.parse_stylesheet_bytes(data)
        self.encoding = encoding.name
        self.bom = data.startswith(b"\xef\xbb\xbf")
        self.output: bytes | None = None
        self.reference_free = False
        self._digest: str | None = None

    def inventory(self, issues: list[str]) -> Iterator[models.StyleInventoryEntry]:
        return inventory_rules(
            self.rules, issues, resource=self.resource, origin="external", checksum=self.snapshot()
        )

    def snapshot(self) -> str:
        if self._digest is None:
            self._digest = document.slot_digest(css.serialize(self.rules))
        return self._digest

    def query(self, request: QueryRequest) -> QueryResult:
        if request.kind == "style_inventory":
            issues: list[str] = []
            return inventory_page(self.inventory(issues), issues, request)
        return query_rule_rows(self.rules, self.snapshot(), request)

    def edit(self, operation: RuleListEdit) -> Change | None:
        if self.encoding != "utf-8" or any(rule.type == "error" for rule in self.rules):
            raise EPUBError("INVALID_CSS", "Expected valid UTF-8 stylesheet")
        before = self.snapshot()
        require_target_digest(before, operation.expected_sha256, "Stylesheet snapshot differs")
        self.reference_free = edit_rules(self.rules, operation)
        changed = self.output is not None
        self.output = None
        data = syntax.stylesheet_bytes(self.rules, bom=self.bom)
        after = hashlib.sha256(memoryview(data)[3:] if self.bom else data).hexdigest()
        self._digest = after
        if changed or before != after:
            self.output = data
        if before == after:
            return None
        return Change.at(operation.operation, self.resource, before, after)

    def serialize(self) -> bytes:
        return (
            self.output
            if self.output is not None
            else syntax.stylesheet_bytes(self.rules, bom=self.bom)
        )


class Stylesheet(StylesheetData):
    def __init__(self, package: Package, resource: str):
        super().__init__(resource, read_xml(package.archive, resource))


class StyleEdits:
    def __init__(self, package: Package):
        self.package = package
        self.paths = stylesheet_paths(package)
        self.sheets: dict[str, Stylesheet] = {}

    def replace(self, op: RuleListEdit) -> tuple[Change | None, bool]:
        if op.path is not None:
            raise EPUBError("INVALID_TARGET", "Embedded CSS requires a document node")
        if op.resource not in self.paths:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared stylesheet")
        if op.resource not in self.sheets:
            self.sheets[op.resource] = Stylesheet(self.package, op.resource)
        sheet = self.sheets[op.resource]
        change = sheet.edit(op)
        return change, change is None or sheet.reference_free

    def flush(self, overlay: dict[str, bytes]) -> None:
        while self.sheets:
            resource, sheet = self.sheets.popitem()
            if sheet.output is not None:
                overlay[resource] = sheet.output


def selector_match(resource: str, node: Any) -> models.SelectorMatch:
    return models.SelectorMatch(
        resource=resource,
        path=document.element_path(node),
        tag=node.tag,
        id=node.get("id"),
        classes=node.get("class", "").split(),
    )


def query_selector(reader: document.DocumentReader, request: QueryRequest) -> QueryResult:
    if request.selector is None:
        raise EPUBError("INVALID_QUERY", "Selector query requires selector")
    try:
        compiled = cssselect2.compile_selector_list(
            request.selector,
            namespaces={
                None: "http://www.w3.org/1999/xhtml",
                "h": "http://www.w3.org/1999/xhtml",
                "svg": "http://www.w3.org/2000/svg",
            },
        )
    except cssselect2.SelectorError as exc:
        raise EPUBError("INVALID_SELECTOR", str(exc)) from exc
    if any(item.pseudo_element is not None for item in compiled):
        raise EPUBError("UNSUPPORTED_SELECTOR", "Pseudo-elements are not actual DOM elements")
    documents = reader.select(request.resource)

    def matching_nodes() -> Iterator[tuple[str, Any]]:
        for doc in documents:
            root = cssselect2.ElementWrapper.from_xml_root(reader(doc.resource).getroot())
            for element in root.iter_subtree():
                if any(item.test(element) for item in compiled):
                    yield doc.resource, element.etree_element

    matches, next_offset = page_items(matching_nodes(), request, lambda pair: selector_match(*pair))
    return QueryResult(selector_matches=matches, next_offset=next_offset)


def embedded_node(tree: Any, path: list[int]) -> Any:
    node = document.locate_element(tree, path)
    if node.tag != XHTML + "style" or not document.scoped_node(node, "head"):
        raise EPUBError("INVALID_TARGET", "Expected a static head style element")
    if node.get("type", "text/css").strip().lower() != "text/css":
        raise EPUBError("UNSUPPORTED_CSS", "Expected CSS style element")
    return node


def edit_embedded(edits: document.DocumentEdits, op: RuleListEdit) -> Change | None:
    assert op.path is not None
    node = embedded_node(edits.document(op.resource), op.path)
    before = require_target_digest(
        document.node_sha256(node), op.expected_sha256, "Embedded stylesheet node digest differs"
    )
    rules = css.parse_stylesheet(node.text or "")
    if any(rule.type == "error" for rule in rules):
        raise EPUBError("INVALID_CSS", "Embedded stylesheet contains parse errors")
    original = css.serialize(rules)
    edit_rules(rules, op)
    after = css.serialize(rules)
    if original == after:
        return None
    if len(after.encode("utf-8")) > MAX_XML_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Embedded CSS exceeds byte limit")
    node.text = after
    edits.dirty.add(op.resource)
    return Change.at(op.operation, op.resource, before, document.node_sha256(node), path=op.path)


def query_embedded(tree: Any, request: QueryRequest) -> QueryResult:
    assert request.path is not None
    node = embedded_node(tree, request.path)
    return query_rule_rows(
        css.parse_stylesheet(node.text or ""), document.node_sha256(node), request
    )


def query_embedded_rules(reader: document.DocumentReader, request: QueryRequest) -> QueryResult:
    if request.resource not in reader.paths:
        raise EPUBError("INVALID_TARGET", "Expected declared XHTML document")
    assert request.resource is not None
    return query_embedded(reader(request.resource), request)


def query_rule_rows(top: list[Any], checksum: str, request: QueryRequest) -> QueryResult:
    if request.resource is None:
        raise EPUBError("INVALID_QUERY", "Rule query requires a resource")
    if any(rule.type == "error" for rule in top):
        raise EPUBError("INVALID_CSS", "Stylesheet contains parse errors")
    rules, _ = nested_rules(top, request.rule_parent)
    page, following = page_slice(rules, request)
    rows = []
    for index, rule in enumerate(page, request.offset):
        text = css.serialize([rule])
        rows.append(
            models.RuleInfo(
                resource=request.resource,
                path=request.path,
                index=index,
                parent_path=request.rule_parent,
                type=rule.type,
                css=text if len(text) <= 100_000 else None,
                stylesheet_sha256=checksum,
            )
        )
    return QueryResult(rules=rows, stylesheet_sha256=checksum, next_offset=following)


def edit_inline(edits: document.DocumentEdits, op: models.InlineDeclarationEdit) -> Change | None:
    node = edits.checked_node(op)
    declarations = syntax.parse_declarations(node.get("style", ""))
    syntax.validate_declarations(declarations, "Unsupported inline declaration list")
    edit_css_items(declarations, op)
    return edits.write_attribute(node, op, css.serialize(declarations) if declarations else None)


def inventory_declarations(
    declarations: list[Any],
    issues: list[str],
    *,
    resource: str,
    origin: Any,
    checksum: str,
    path: list[int] | None = None,
    rule_path: list[int] | None = None,
    selector: str | None = None,
    conditions: list[str] | None = None,
) -> Iterator[models.StyleInventoryEntry]:
    for index, item in enumerate(declarations):
        if item.type in {"whitespace", "comment"}:
            continue
        if item.type != "declaration" or not syntax.valid_tokens(item.value):
            if len(issues) < 100:
                issues.append(f"{resource}: unsupported declaration")
            continue
        yield models.StyleInventoryEntry(
            resource=resource,
            origin=origin,
            path=path,
            rule_path=rule_path or [],
            selector=selector,
            conditions=conditions or [],
            index=index,
            property=item.name,
            value=syntax.value_text(item),
            important=item.important,
            expected_sha256=checksum,
        )


def inventory_rules(
    rules: list[Any],
    issues: list[str],
    *,
    resource: str,
    origin: Any,
    checksum: str,
    path: list[int] | None = None,
) -> Iterator[models.StyleInventoryEntry]:
    for rule, address, conditions in syntax.walk_rules(rules, syntax.GROUP_RULES):
        if declaration_rule(rule):
            label = css.serialize(rule.prelude).strip()
            if rule.type == "at-rule":
                label = "@" + rule.lower_at_keyword + " " + label
            yield from inventory_declarations(
                syntax.parse_declarations(rule.content),
                issues,
                resource=resource,
                origin=origin,
                checksum=checksum,
                path=path,
                rule_path=list(address),
                selector=label,
                conditions=list(conditions),
            )
        elif rule.type not in {"whitespace", "comment"} and len(issues) < 100:
            issues.append(f"{resource}: unexpanded {rule.type} rule at {list(address)}")


class StylesheetReader:
    def __init__(
        self, package: Package, rows: list[models.ResourceInfo], requests: list[QueryRequest] | None
    ):
        self.package = package
        self.paths = {
            row.resource
            for row in rows
            if row.media_type == "text/css" and row.resource is not None
        }
        self.last_sheet = {
            q.resource: index
            for index, q in enumerate(requests or ())
            if q.kind in ("style_inventory", "rules") and q.path is None
        }
        self.sheet: Stylesheet | None = None

    def read(self, resource: str, index: int) -> Stylesheet:
        if self.sheet is None or self.sheet.resource != resource:
            self.sheet = None
            self.sheet = Stylesheet(self.package, resource)
        sheet = self.sheet
        if self.last_sheet.get(resource, -1) <= index:
            self.sheet = None
        return sheet

    def query(self, request: QueryRequest, reader: document.DocumentReader) -> QueryResult:
        package = self.package
        paths = self.paths
        if request.kind == "rules":
            if request.resource is None or request.resource not in paths:
                raise EPUBError("INVALID_QUERY", "Rule query requires declared stylesheet")
            return self.read(request.resource, reader.index).query(request)
        documents = reader.paths
        if request.resource is None:
            resources = paths | documents
        elif request.resource in paths:
            return self.read(request.resource, reader.index).query(request)
        elif request.resource in documents:
            resources = {request.resource}
        else:
            raise EPUBError("INVALID_TARGET", "Expected declared CSS or XHTML resource")
        issues: list[str] = []

        def entries() -> Iterator[models.StyleInventoryEntry]:
            total = 0
            for resource in sorted(resources):
                total += package.archive.getinfo(resource).file_size
                reject_if(
                    total > 128 * 1024**2, "RESOURCE_LIMIT", "Style inventory exceeds byte limit"
                )
                if resource in paths:
                    yield from self.read(resource, reader.index).inventory(issues)
                    continue
                tree = reader(resource)
                for node in tree.iter("*"):
                    if node.tag == XHTML + "style":
                        yield from inventory_rules(
                            css.parse_stylesheet(node.text or ""),
                            issues,
                            resource=resource,
                            origin="embedded",
                            checksum=document.node_sha256(node),
                            path=document.element_path(node),
                        )
                    if (style := node.get("style")) is not None and document.eligible(node):
                        yield from inventory_declarations(
                            syntax.parse_declarations(style),
                            issues,
                            resource=resource,
                            origin="inline",
                            checksum=document.node_sha256(node),
                            path=document.element_path(node),
                        )

        return inventory_page(entries(), issues, request)


def inventory_page(
    entries: Iterable[models.StyleInventoryEntry], issues: list[str], request: QueryRequest
) -> QueryResult:
    def matching_entries() -> Iterator[models.StyleInventoryEntry]:
        for count, row in enumerate(entries):
            if count >= 100_000:
                raise EPUBError("RESOURCE_LIMIT", "Style inventory exceeds declaration limit")
            if request.selector in (None, row.selector):
                yield row

    rows, next_offset = page_items(matching_entries(), request, lambda row: row)
    return QueryResult(style_inventory=rows, issues=issues, next_offset=next_offset)


def copy_style_between(
    package: Package, op: models.StyleCopyBetween, overlay: dict[str, bytes]
) -> Change:
    from copy import deepcopy
    from urllib.parse import urlsplit

    from epubkit.book.paths import relative_href
    from epubkit.tools.resources.references import ReferenceScan

    source, destination = op.resource, op.destination
    if source == destination or package.version != "3.0":
        raise EPUBError("INVALID_TARGET", "Expected distinct EPUB 3 documents")
    edits = document.ContentEdits(package)
    first = edits.document(source)
    second = edits.document(destination)
    node = document.locate_element(first, op.path)
    head = second.getroot().find(XHTML + "head")
    if (
        head is None
        or not document.scoped_node(node, "head")
        or node.tag not in {XHTML + "style", XHTML + "link"}
    ):
        raise EPUBError("INVALID_TARGET", "Expected static head stylesheet node")
    if (
        document.node_sha256(node) != op.expected_sha256
        or document.node_sha256(head) != op.head_sha256
    ):
        raise EPUBError("STALE_TARGET", "Stylesheet or destination head digest differs")
    if op.position > len(head):
        raise EPUBError("INVALID_TARGET", "Stylesheet insertion position exceeds head")
    for tree in (first, second):
        if any(
            element.tag == XHTML + "base"
            or element.get("{http://www.w3.org/XML/1998/namespace}base") is not None
            for element in tree.iter()
            if isinstance(element.tag, str)
        ):
            raise EPUBError("UNSUPPORTED_TARGET", "Base URI changes require review")
    allowed = {"type", "media"}
    if node.tag == XHTML + "link":
        allowed |= {"rel", "href"}
        if node.get("rel", "").lower().split() != ["stylesheet"]:
            raise EPUBError("INVALID_TARGET", "Expected stylesheet link")
    if set(node.attrib) - allowed or node.get("type", "text/css").lower() != "text/css":
        raise EPUBError("UNSUPPORTED_TARGET", "Unsupported stylesheet attributes")
    clone = deepcopy(node)
    clone.tail = None
    declared = package.resource_paths()
    stylesheets = stylesheet_paths(package)

    def relocate(
        resource: str, attribute: str, href: str, target: str, fragment: str | None, origin: Any
    ) -> str:
        if attribute == "css.id-selector":
            return href
        if not urlsplit(href).path or fragment is not None:
            raise EPUBError("UNSUPPORTED_TARGET", "Stylesheet fragment dependency requires review")
        if target not in declared or (
            attribute in {"href", "css.import"} and target not in stylesheets
        ):
            raise EPUBError("INVALID_TARGET", "Undeclared stylesheet dependency")
        return relative_href(destination, target)

    scan = ReferenceScan(package, rewrite=relocate)
    if node.tag == XHTML + "link":
        clone.set("href", scan.uri(source, "href", node.get("href", "")))
    else:
        clone.text = scan.embedded_stylesheet(source, node.text or "")
    scan.require_complete("Cannot safely copy stylesheet dependencies")
    if any(
        child.tag == clone.tag
        and dict(child.attrib) == dict(clone.attrib)
        and (child.text or "") == (clone.text or "")
        for child in head
    ):
        raise EPUBError("OUTPUT_CONFLICT", "Destination already contains stylesheet")
    head.insert(op.position, clone)
    edits.dirty.add(destination)
    edits.flush(overlay)
    return Change.at(
        op.operation,
        destination,
        op.expected_sha256,
        document.node_sha256(clone),
        path=document.element_path(clone),
    )
