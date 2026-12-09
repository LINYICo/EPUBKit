from collections.abc import Iterator
from importlib import import_module
from typing import Any

from epubkit.book.archive import MAX_XML_BYTES, read_xml
from epubkit.book.package import Package
from epubkit.models import (
    Change,
    DeclarationEdit,
    EPUBError,
    InlineDeclarationEdit,
    QueryRequest,
    QueryResult,
    RuleEdit,
    RuleInfo,
    SelectorMatch,
    StyleCopyBetween,
    StyleDeclaration,
    StyleInventoryEntry,
    StyleReplace,
)
from epubkit.tools.content import (
    XHTML,
    ContentEdits,
    DocumentEdits,
    element_path,
    locate_element,
    node_sha256,
    read_document,
    scoped_node,
    slot_digest,
)

css: Any = import_module("tinycss2")
selectors: Any = import_module("cssselect2")


def stylesheet_bytes(rules: list[Any], *, bom: bool = False) -> bytes:
    prefix = b"\xef\xbb\xbf" if bom else b""
    data = prefix + css.serialize(rules).encode("utf-8")
    if len(data) > MAX_XML_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Edited CSS exceeds byte limit")
    return data


def stylesheet_paths(package: Package) -> set[str]:
    return {
        item.resource
        for item in package.resources()
        if item.media_type == "text/css" and item.resource is not None
    }


def value_text(declaration: Any) -> str:
    return css.serialize(declaration.value).strip()


def valid_tokens(tokens: list[Any], depth: int = 0) -> bool:
    if depth > 64:
        return False
    for token in tokens:
        if token.type in {"error", "{} block", "at-keyword"}:
            return False
        if token.type == "function" and not valid_tokens(token.arguments, depth + 1):
            return False
        if token.type in {"[] block", "() block"} and not valid_tokens(
            token.content, depth + 1
        ):
            return False
    return True


GROUP_RULES = {
    "media",
    "supports",
    "layer",
    "container",
    "keyframes",
    "-webkit-keyframes",
}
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
        return (
            rule.type != "qualified-rule" or bool(css.serialize(rule.prelude).strip())
        ) and all(
            item.type in {"comment", "whitespace"}
            or (item.type == "declaration" and valid_tokens(item.value))
            for item in css.parse_declaration_list(rule.content)
        )
    if (
        rule.type == "at-rule"
        and rule.lower_at_keyword in GROUP_RULES
        and rule.content is not None
    ):
        return all(
            child.type in {"whitespace", "comment"} or valid_rule(child, depth + 1)
            for child in css.parse_rule_list(rule.content)
        )
    return False


def nested_rules(
    rules: list[Any], path: list[int]
) -> tuple[list[Any], list[tuple[Any, list[Any]]]]:
    parents = []
    for index in path:
        if index >= len(rules):
            raise EPUBError("STALE_TARGET", "Nested CSS rule path differs")
        rule = rules[index]
        if (
            rule.type != "at-rule"
            or rule.lower_at_keyword not in GROUP_RULES
            or rule.content is None
        ):
            raise EPUBError("UNSUPPORTED_CSS", "Expected supported grouping rule")
        rules = css.parse_rule_list(rule.content)
        if any(child.type == "error" for child in rules):
            raise EPUBError("INVALID_CSS", "Nested CSS contains parse errors")
        parents.append((rule, rules))
    return rules, parents


SCALAR_PROPERTIES = {
    "color",
    "background-color",
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "line-height",
    "letter-spacing",
    "word-spacing",
    "text-align",
    "text-indent",
    "margin",
    "margin-top",
    "margin-bottom",
    "margin-left",
    "margin-right",
    "padding",
    "padding-top",
    "padding-bottom",
    "padding-left",
    "padding-right",
}


def scalar_declaration(item: Any) -> bool:
    return (
        item.type == "declaration"
        and item.lower_name in SCALAR_PROPERTIES
        and all(
            token.type
            in {
                "whitespace",
                "comment",
                "ident",
                "number",
                "dimension",
                "percentage",
                "hash",
                "string",
            }
            or (token.type == "literal" and token.value == ",")
            for token in item.value
        )
    )


def edit_rules(top: list[Any], operation: RuleEdit | DeclarationEdit) -> bool:
    reference_free = False
    rules, parents = nested_rules(top, operation.parent_path)
    if isinstance(operation, RuleEdit):
        index = operation.index
        if operation.operation == "style.rule_add":
            if index > len(rules) or operation.css is None:
                raise EPUBError("INVALID_CSS", "Invalid rule insertion")
            new = css.parse_one_rule(operation.css)
            if not valid_rule(new):
                raise EPUBError(
                    "UNSUPPORTED_CSS",
                    "Expected supported declaration or grouping rule",
                )
            rules.insert(index, new)
        else:
            if index >= len(rules) or not valid_rule(rules[index]):
                raise EPUBError("INVALID_CSS", "Expected supported existing rule")
            if operation.operation == "style.rule_remove":
                if operation.css is not None:
                    raise EPUBError("INVALID_CSS", "Removal cannot supply CSS")
                rules.pop(index)
            else:
                if operation.css is None:
                    raise EPUBError("INVALID_CSS", "Replacement requires CSS")
                new = css.parse_one_rule(operation.css)
                if not valid_rule(new):
                    raise EPUBError(
                        "UNSUPPORTED_CSS",
                        "Expected supported declaration or grouping rule",
                    )
                rules[index] = new
    else:
        if operation.rule >= len(rules) or not declaration_rule(rules[operation.rule]):
            raise EPUBError("INVALID_CSS", "Expected existing declaration rule")
        rule = rules[operation.rule]
        declarations = css.parse_declaration_list(rule.content)
        if any(
            item.type not in {"declaration", "comment", "whitespace"}
            for item in declarations
        ):
            raise EPUBError("INVALID_CSS", "Unsupported declaration list")
        if operation.operation == "style.declaration_remove":
            if (
                operation.css is not None
                or operation.index >= len(declarations)
                or declarations[operation.index].type != "declaration"
            ):
                raise EPUBError("INVALID_CSS", "Expected existing declaration")
            declarations.pop(operation.index)
        else:
            if operation.css is None or operation.index > len(declarations):
                raise EPUBError("INVALID_CSS", "Invalid declaration edit")
            parsed = css.parse_declaration_list(
                operation.css, skip_whitespace=True, skip_comments=True
            )
            if (
                len(parsed) != 1
                or parsed[0].type != "declaration"
                or not valid_tokens(parsed[0].value)
            ):
                raise EPUBError("INVALID_CSS", "Expected one declaration")
            if operation.operation == "style.declaration_add":
                declarations.insert(operation.index, parsed[0])
            else:
                if (
                    operation.index >= len(declarations)
                    or declarations[operation.index].type != "declaration"
                ):
                    raise EPUBError("INVALID_CSS", "Expected existing declaration")
                previous = declarations[operation.index]
                reference_free = (
                    previous.lower_name == parsed[0].lower_name
                    and scalar_declaration(previous)
                    and scalar_declaration(parsed[0])
                )
                declarations[operation.index] = parsed[0]
        rule.content = css.parse_component_value_list(css.serialize(declarations))
    for parent, children in reversed(parents):
        parent.content = css.parse_component_value_list(css.serialize(children))
    return reference_free


class StylesheetData:
    def __init__(self, resource: str, data: bytes):
        self.resource = resource
        self.rules, encoding = css.parse_stylesheet_bytes(data)
        self.encoding = encoding.name
        self.bom = data.startswith(b"\xef\xbb\xbf")
        self.declarations: dict[int, list[Any]] = {}
        self.dirty: set[int] = set()
        self.structure_dirty = False
        self.reference_free = False

    def declarations_for(self, index: int) -> list[Any]:
        if index not in self.declarations:
            self.declarations[index] = css.parse_declaration_list(
                self.rules[index].content
            )
        return self.declarations[index]

    def rows(self) -> Iterator[StyleDeclaration]:
        for index, rule in enumerate(self.rules):
            if rule.type != "qualified-rule":
                continue
            selector = css.serialize(rule.prelude).strip()
            for position, declaration in enumerate(self.declarations_for(index)):
                if declaration.type != "declaration":
                    continue
                yield StyleDeclaration(
                    resource=self.resource,
                    rule=index,
                    selector=selector,
                    declaration=position,
                    property=declaration.name,
                    value=value_text(declaration),
                    important=declaration.important,
                )

    def replace(self, operation: StyleReplace) -> Change | None:
        if self.encoding != "utf-8":
            raise EPUBError("UNSUPPORTED_CSS", "Only UTF-8 stylesheets can be edited")
        if any(rule.type == "error" for rule in self.rules):
            raise EPUBError("INVALID_CSS", "Stylesheet contains parse errors")
        if operation.rule >= len(self.rules):
            raise EPUBError("STALE_TARGET", "CSS rule no longer exists")
        rule = self.rules[operation.rule]
        if (
            rule.type != "qualified-rule"
            or css.serialize(rule.prelude).strip() != operation.selector
        ):
            raise EPUBError("STALE_TARGET", "CSS rule selector differs")
        declarations = self.declarations_for(operation.rule)
        if any(
            item.type not in {"declaration", "whitespace", "comment"}
            for item in declarations
        ):
            raise EPUBError(
                "UNSUPPORTED_CSS", "Rule contains nested or unsupported syntax"
            )
        if operation.declaration >= len(declarations):
            raise EPUBError("STALE_TARGET", "CSS declaration no longer exists")
        target = declarations[operation.declaration]
        if (
            target.type != "declaration"
            or target.name != operation.property
            or value_text(target) != operation.expected
            or target.important != operation.expected_important
        ):
            raise EPUBError("STALE_TARGET", "CSS declaration differs from expectation")
        if not operation.value.strip():
            raise EPUBError("INVALID_CSS", "Replacement value must not be blank")
        if (
            operation.value.strip() == operation.expected
            and operation.important == target.important
        ):
            return None
        new = css.parse_declaration_list(
            target.name
            + ":"
            + operation.value
            + (" !important" if operation.important else "")
        )
        if (
            len(new) != 1
            or new[0].type != "declaration"
            or new[0].name != target.name
            or new[0].important != operation.important
            or value_text(new[0]) != operation.value.strip()
        ):
            raise EPUBError("INVALID_CSS", "Replacement must be one declaration value")
        if not valid_tokens(new[0].value):
            raise EPUBError("INVALID_CSS", "Replacement contains a CSS parse error")
        target.value = new[0].value
        target.important = operation.important
        self.dirty.add(operation.rule)
        return Change(
            field="style." + target.name,
            before=operation.expected
            + (" !important" if operation.expected_important else ""),
            after=value_text(target) + (" !important" if target.important else ""),
            resource=self.resource,
            rule=operation.rule,
            declaration=operation.declaration,
        )

    def snapshot(self) -> str:
        self.synchronize()
        return slot_digest(css.serialize(self.rules))

    def edit(self, operation: RuleEdit | DeclarationEdit) -> Change | None:
        if self.encoding != "utf-8" or any(rule.type == "error" for rule in self.rules):
            raise EPUBError("INVALID_CSS", "Expected valid UTF-8 stylesheet")
        before = self.snapshot()
        if before != operation.expected_sha256:
            raise EPUBError("STALE_TARGET", "Stylesheet snapshot differs")
        self.declarations.clear()
        self.reference_free = edit_rules(self.rules, operation)
        after = self.snapshot()
        if before == after:
            return None
        self.structure_dirty = True
        return Change(
            field=operation.operation,
            before=before,
            after=after,
            resource=self.resource,
        )

    def synchronize(self) -> None:
        for index in self.dirty:
            self.rules[index].content = css.parse_component_value_list(
                css.serialize(self.declarations.pop(index)),
            )
        if self.dirty:
            self.structure_dirty = True
        self.dirty.clear()

    def serialize(self) -> bytes:
        self.synchronize()
        return stylesheet_bytes(self.rules, bom=self.bom)


class Stylesheet(StylesheetData):
    def __init__(self, package: Package, resource: str):
        super().__init__(resource, read_xml(package.archive, resource))


class StyleEdits:
    def __init__(self, package: Package):
        self.package = package
        self.paths = stylesheet_paths(package)
        self.sheets: dict[str, Stylesheet] = {}
        self.reference_free = False

    def replace(
        self, operation: StyleReplace | RuleEdit | DeclarationEdit
    ) -> Change | None:
        if (
            isinstance(operation, (RuleEdit, DeclarationEdit))
            and operation.path is not None
        ):
            raise EPUBError("INVALID_TARGET", "Embedded CSS requires a document node")
        if operation.resource not in self.paths:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared stylesheet")
        if operation.resource not in self.sheets:
            self.sheets[operation.resource] = Stylesheet(
                self.package, operation.resource
            )
        sheet = self.sheets[operation.resource]
        if isinstance(operation, StyleReplace):
            self.reference_free = False
            return sheet.replace(operation)
        change = sheet.edit(operation)
        self.reference_free = sheet.reference_free
        return change

    def flush(self, overlay: dict[str, bytes]) -> None:
        for resource, sheet in self.sheets.items():
            if sheet.dirty or sheet.structure_dirty:
                overlay[resource] = sheet.serialize()


def query_styles(package: Package, request: QueryRequest) -> QueryResult:
    paths = sorted(stylesheet_paths(package))
    if request.resource is not None:
        if request.resource not in paths:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared stylesheet")
        paths = [request.resource]
    matches = []
    skipped = 0
    for resource in paths:
        sheet = Stylesheet(package, resource)
        for row in sheet.rows():
            if request.selector is not None and row.selector != request.selector:
                continue
            if skipped < request.offset:
                skipped += 1
                continue
            if len(matches) == request.limit:
                return QueryResult(
                    styles=matches, next_offset=request.offset + request.limit
                )
            matches.append(row)
    return QueryResult(styles=matches)


def query_selector(package: Package, request: QueryRequest) -> QueryResult:
    if request.selector is None:
        raise EPUBError("INVALID_QUERY", "Selector query requires selector")
    try:
        compiled = selectors.compile_selector_list(
            request.selector,
            namespaces={
                None: "http://www.w3.org/1999/xhtml",
                "h": "http://www.w3.org/1999/xhtml",
                "svg": "http://www.w3.org/2000/svg",
            },
        )
    except selectors.SelectorError as exc:
        raise EPUBError("INVALID_SELECTOR", str(exc)) from exc
    if any(item.pseudo_element is not None for item in compiled):
        raise EPUBError(
            "UNSUPPORTED_SELECTOR", "Pseudo-elements are not actual DOM elements"
        )
    documents = package.documents()
    if request.resource is not None:
        documents = [doc for doc in documents if doc.resource == request.resource]
        if not documents:
            raise EPUBError(
                "INVALID_TARGET", "Resource is not a declared XHTML document"
            )
    matches = []
    skipped = 0
    for doc in documents:
        root = selectors.ElementWrapper.from_xml_root(
            read_document(package, doc.resource).getroot()
        )
        for element in root.iter_subtree():
            if not any(item.test(element) for item in compiled):
                continue
            if skipped < request.offset:
                skipped += 1
                continue
            if len(matches) == request.limit:
                return QueryResult(
                    selector_matches=matches, next_offset=request.offset + request.limit
                )
            node = element.etree_element
            matches.append(
                SelectorMatch(
                    resource=doc.resource,
                    path=element_path(node),
                    tag=node.tag,
                    id=node.get("id"),
                    classes=node.get("class", "").split(),
                )
            )
    return QueryResult(selector_matches=matches)


def embedded_node(tree: Any, path: list[int]) -> Any:
    node = locate_element(tree, path)
    if node.tag != XHTML + "style" or not scoped_node(node, "head"):
        raise EPUBError("INVALID_TARGET", "Expected a static head style element")
    if node.get("type", "text/css").strip().lower() != "text/css":
        raise EPUBError("UNSUPPORTED_CSS", "Expected CSS style element")
    return node


def edit_embedded(
    edits: DocumentEdits, operation: RuleEdit | DeclarationEdit
) -> Change | None:
    assert operation.path is not None
    node = embedded_node(edits.document(operation.resource), operation.path)
    before = node_sha256(node)
    if before != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Embedded stylesheet node digest differs")
    rules = css.parse_stylesheet(node.text or "")
    if any(rule.type == "error" for rule in rules):
        raise EPUBError("INVALID_CSS", "Embedded stylesheet contains parse errors")
    original = css.serialize(rules)
    edit_rules(rules, operation)
    after = css.serialize(rules)
    if original == after:
        return None
    if len(after.encode("utf-8")) > MAX_XML_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Embedded CSS exceeds byte limit")
    node.text = after
    edits.dirty.add(operation.resource)
    return Change(
        field=operation.operation,
        before=before,
        after=node_sha256(node),
        resource=operation.resource,
        path=operation.path,
    )


def query_rules(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource is None:
        raise EPUBError("INVALID_QUERY", "Rule query requires a resource")
    if request.path is not None:
        if request.resource not in {doc.resource for doc in package.documents()}:
            raise EPUBError("INVALID_TARGET", "Expected declared XHTML document")
        node = embedded_node(read_document(package, request.resource), request.path)
        top = css.parse_stylesheet(node.text or "")
        checksum = node_sha256(node)
    else:
        if request.resource not in stylesheet_paths(package):
            raise EPUBError("INVALID_QUERY", "Rule query requires declared stylesheet")
        sheet = Stylesheet(package, request.resource)
        top = sheet.rules
        checksum = sheet.snapshot()
    return query_rule_rows(top, checksum, request)


def query_rule_rows(
    top: list[Any], checksum: str, request: QueryRequest
) -> QueryResult:
    if request.resource is None:
        raise EPUBError("INVALID_QUERY", "Rule query requires a resource")
    if any(rule.type == "error" for rule in top):
        raise EPUBError("INVALID_CSS", "Stylesheet contains parse errors")
    rules, _ = nested_rules(top, request.rule_parent)
    end = request.offset + request.limit
    rows = []
    for index in range(request.offset, min(end, len(rules))):
        rule = rules[index]
        if rule.type == "error":
            continue
        text = css.serialize([rule])
        rows.append(
            RuleInfo(
                resource=request.resource,
                path=request.path,
                index=index,
                parent_path=request.rule_parent,
                type=rule.type,
                css=text if len(text) <= 100_000 else None,
                stylesheet_sha256=checksum,
            )
        )
    return QueryResult(
        rules=rows,
        stylesheet_sha256=checksum,
        next_offset=end if end < len(rules) else None,
    )


def edit_inline(
    edits: DocumentEdits, operation: InlineDeclarationEdit
) -> Change | None:
    node = locate_element(edits.document(operation.resource), operation.path)
    if not scoped_node(node, "body") or node_sha256(node) != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Inline style node digest differs")
    before = node.get("style")
    declarations = css.parse_declaration_list(before or "")
    if any(
        item.type not in {"declaration", "comment", "whitespace"}
        or (item.type == "declaration" and not valid_tokens(item.value))
        for item in declarations
    ):
        raise EPUBError("INVALID_CSS", "Unsupported inline declaration list")
    index = operation.index
    if operation.operation == "style.inline_remove":
        if (
            operation.css is not None
            or index >= len(declarations)
            or declarations[index].type != "declaration"
        ):
            raise EPUBError("INVALID_CSS", "Expected existing inline declaration")
        declarations.pop(index)
    else:
        if operation.css is None or index > len(declarations):
            raise EPUBError("INVALID_CSS", "Invalid inline declaration edit")
        parsed = css.parse_declaration_list(
            operation.css, skip_comments=True, skip_whitespace=True
        )
        if (
            len(parsed) != 1
            or parsed[0].type != "declaration"
            or not value_text(parsed[0])
            or not valid_tokens(parsed[0].value)
        ):
            raise EPUBError("INVALID_CSS", "Expected one inline declaration")
        if operation.operation == "style.inline_add":
            declarations.insert(index, parsed[0])
        else:
            if index >= len(declarations) or declarations[index].type != "declaration":
                raise EPUBError("INVALID_CSS", "Expected existing inline declaration")
            declarations[index] = parsed[0]
    after = css.serialize(declarations) if declarations else None
    if after == before:
        return None
    if after is None:
        del node.attrib["style"]
    else:
        node.set("style", after)
    edits.dirty.add(operation.resource)
    return Change(
        field=operation.operation,
        before=before,
        after=after,
        resource=operation.resource,
        path=operation.path,
        declaration=index,
    )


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
) -> Iterator[StyleInventoryEntry]:
    for index, item in enumerate(declarations):
        if item.type in {"whitespace", "comment"}:
            continue
        if item.type != "declaration" or not valid_tokens(item.value):
            if len(issues) < 100:
                issues.append(f"{resource}: unsupported declaration")
            continue
        yield StyleInventoryEntry(
            resource=resource,
            origin=origin,
            path=path,
            rule_path=rule_path or [],
            selector=selector,
            conditions=conditions or [],
            index=index,
            property=item.name,
            value=value_text(item),
            important=item.important,
            expected_sha256=checksum,
        )


def walk_rules(
    rules: list[Any],
    groups: set[str],
    prefix: tuple[int, ...] = (),
    conditions: tuple[str, ...] = (),
) -> Iterator[tuple[Any, tuple[int, ...], tuple[str, ...]]]:
    if len(prefix) > 32:
        raise EPUBError("RESOURCE_LIMIT", "CSS rule nesting exceeds limit")
    for index, rule in enumerate(rules):
        address = (*prefix, index)
        if (
            rule.type == "at-rule"
            and rule.lower_at_keyword in groups
            and rule.content is not None
        ):
            label = (
                "@" + rule.lower_at_keyword + " " + css.serialize(rule.prelude).strip()
            )
            yield from walk_rules(
                css.parse_rule_list(rule.content), groups, address, (*conditions, label)
            )
        else:
            yield rule, address, conditions


def inventory_rules(
    rules: list[Any],
    issues: list[str],
    *,
    resource: str,
    origin: Any,
    checksum: str,
    path: list[int] | None = None,
) -> Iterator[StyleInventoryEntry]:
    for rule, address, conditions in walk_rules(rules, GROUP_RULES):
        if declaration_rule(rule):
            label = css.serialize(rule.prelude).strip()
            if rule.type == "at-rule":
                label = "@" + rule.lower_at_keyword + " " + label
            yield from inventory_declarations(
                css.parse_declaration_list(rule.content),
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


def query_style_inventory(package: Package, request: QueryRequest) -> QueryResult:
    paths = stylesheet_paths(package)
    documents = {doc.resource for doc in package.documents()}
    if request.resource is not None and request.resource not in paths | documents:
        raise EPUBError("INVALID_TARGET", "Expected declared CSS or XHTML resource")
    issues: list[str] = []

    def entries() -> Iterator[StyleInventoryEntry]:
        total = 0
        for resource in sorted(paths | documents):
            if request.resource is not None and resource != request.resource:
                continue
            total += package.archive.getinfo(resource).file_size
            if total > 128 * 1024**2:
                raise EPUBError("RESOURCE_LIMIT", "Style inventory exceeds byte limit")
            if resource in paths:
                sheet = Stylesheet(package, resource)
                yield from inventory_rules(
                    sheet.rules,
                    issues,
                    resource=resource,
                    origin="external",
                    checksum=sheet.snapshot(),
                )
                continue
            tree = read_document(package, resource)
            for node in tree.iter():
                if node.tag == XHTML + "style":
                    yield from inventory_rules(
                        css.parse_stylesheet(node.text or ""),
                        issues,
                        resource=resource,
                        origin="embedded",
                        checksum=node_sha256(node),
                        path=element_path(node),
                    )
                if scoped_node(node, "body") and node.get("style") is not None:
                    yield from inventory_declarations(
                        css.parse_declaration_list(node.get("style")),
                        issues,
                        resource=resource,
                        origin="inline",
                        checksum=node_sha256(node),
                        path=element_path(node),
                    )

    rows = []
    matched = 0
    for count, row in enumerate(entries()):
        if count >= 100_000:
            raise EPUBError(
                "RESOURCE_LIMIT", "Style inventory exceeds declaration limit"
            )
        if request.selector is not None and row.selector != request.selector:
            continue
        if matched < request.offset:
            matched += 1
            continue
        if len(rows) == request.limit:
            return QueryResult(
                style_inventory=rows,
                issues=issues,
                next_offset=request.offset + request.limit,
            )
        rows.append(row)
    return QueryResult(style_inventory=rows, issues=issues)


def copy_style_between(
    package: Package, operation: StyleCopyBetween, overlay: dict[str, bytes]
) -> Change:
    from copy import deepcopy
    from urllib.parse import urlsplit

    from epubkit.book.paths import relative_href
    from epubkit.tools.resources import ReferenceScan

    source, destination = operation.resource, operation.destination
    if source == destination or package.version != "3.0":
        raise EPUBError("INVALID_TARGET", "Expected distinct EPUB 3 documents")
    edits = ContentEdits(package)
    first = edits.document(source)
    second = edits.document(destination)
    node = locate_element(first, operation.path)
    head = second.getroot().find(XHTML + "head")
    if (
        head is None
        or not scoped_node(node, "head")
        or node.tag not in {XHTML + "style", XHTML + "link"}
    ):
        raise EPUBError("INVALID_TARGET", "Expected static head stylesheet node")
    if (
        node_sha256(node) != operation.expected_sha256
        or node_sha256(head) != operation.head_sha256
    ):
        raise EPUBError("STALE_TARGET", "Stylesheet or destination head digest differs")
    if operation.position > len(head):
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
    declared = {
        item.resource for item in package.resources() if item.resource is not None
    }
    stylesheets = stylesheet_paths(package)

    def relocate(
        resource: str,
        attribute: str,
        href: str,
        target: str,
        fragment: str | None,
        origin: Any,
    ) -> str:
        if attribute == "css.id-selector":
            return href
        if not urlsplit(href).path or fragment is not None:
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Stylesheet fragment dependency requires review"
            )
        if target not in declared or (
            attribute in {"href", "css.import"} and target not in stylesheets
        ):
            raise EPUBError("INVALID_TARGET", "Undeclared stylesheet dependency")
        return relative_href(destination, target)

    scan = ReferenceScan(package, relocate=relocate, reject_external=True)
    if node.tag == XHTML + "link":
        clone.set("href", scan.uri(source, "href", node.get("href", "")))
    else:
        clone.text = scan.embedded_stylesheet(source, node.text or "")
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Cannot safely copy stylesheet dependencies",
            {"issues": scan.issues},
        )
    if any(
        child.tag == clone.tag
        and dict(child.attrib) == dict(clone.attrib)
        and (child.text or "") == (clone.text or "")
        for child in head
    ):
        raise EPUBError("OUTPUT_CONFLICT", "Destination already contains stylesheet")
    head.insert(operation.position, clone)
    edits.dirty.add(destination)
    edits.flush(overlay)
    return Change(
        field=operation.operation,
        before=operation.expected_sha256,
        after=node_sha256(clone),
        resource=destination,
        path=element_path(clone),
    )
