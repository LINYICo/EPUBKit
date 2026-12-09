from collections.abc import Iterator
from typing import Any

from epubkit.book.package import Package
from epubkit.models import (
    EPUBError,
    QueryRequest,
    QueryResult,
    SelectorMatch,
    StyleDependency,
)
from epubkit.tools.content import element_path, node_sha256, read_document
from epubkit.tools.css_selectors import compile_static, namespace_bindings
from epubkit.tools.resources import ReferenceScan
from epubkit.tools.styles import (
    Stylesheet,
    css,
    embedded_node,
    selectors,
    stylesheet_paths,
)

GROUPS = {"media", "supports", "layer", "container", "scope", "starting-style"}


def selector_rules(
    rules: list[Any],
    prefix: tuple[int, ...] = (),
    conditions: tuple[str, ...] = (),
) -> Iterator[tuple[Any, list[int], list[str]]]:
    if len(prefix) > 32:
        raise EPUBError("RESOURCE_LIMIT", "Selector inventory nesting exceeds limit")
    for index, rule in enumerate(rules):
        address = (*prefix, index)
        if rule.type == "qualified-rule":
            yield rule, list(address), list(conditions)
        elif (
            rule.type == "at-rule"
            and rule.lower_at_keyword in GROUPS
            and rule.content is not None
        ):
            label = (
                "@" + rule.lower_at_keyword + " " + css.serialize(rule.prelude).strip()
            )
            yield from selector_rules(
                css.parse_rule_list(rule.content), address, (*conditions, label)
            )


def stylesheet_documents(
    package: Package, resource: str
) -> tuple[list[str], list[str]]:
    paths = stylesheet_paths(package)
    documents = {doc.resource for doc in package.documents()}
    scan = ReferenceScan(package, count_targets=paths, reject_external=True)
    scan.run()
    issues = list(scan.issues)
    pending = [resource]
    visited: set[str] = set()
    owners: set[str] = set()
    while pending:
        path = pending.pop()
        if path in visited:
            continue
        visited.add(path)
        links = scan.stylesheet_links.get(path, [])
        if scan.counts[path] != len(links) + 1:
            issues.append(f"{path}: other stylesheet references require review")
        for source in links:
            if source in documents:
                owners.add(source)
            elif source in paths:
                pending.append(source)
            else:
                issues.append(f"{source}: unsupported stylesheet owner")
    return sorted(owners), list(dict.fromkeys(issues))[:100]


def query_dependencies(package: Package, request: QueryRequest) -> QueryResult:
    resource = request.resource
    if resource is None:
        raise EPUBError("INVALID_QUERY", "Style dependencies require a resource")
    if request.path is None:
        if resource not in stylesheet_paths(package):
            raise EPUBError("INVALID_TARGET", "Expected declared stylesheet")
        sheet = Stylesheet(package, resource)
        rules, digest = sheet.rules, sheet.snapshot()
        documents, issues = stylesheet_documents(package, resource)
    else:
        if resource not in {doc.resource for doc in package.documents()}:
            raise EPUBError("INVALID_TARGET", "Expected declared XHTML document")
        node = embedded_node(read_document(package, resource), request.path)
        rules = css.parse_stylesheet(node.text or "")
        digest = node_sha256(node)
        documents, issues = [resource], []
    namespaces, valid = namespace_bindings(rules)
    if not valid:
        issues.append(f"{resource}: invalid stylesheet namespaces")
    if any(rule.type == "error" for rule in rules):
        issues.append(f"{resource}: stylesheet parse errors")
    if package.protected:
        issues.append("Protected publication requires review")
    roots = []
    total = 0
    elements = 0
    for document in documents:
        total += package.archive.getinfo(document).file_size
        if total > 128 * 1024**2:
            raise EPUBError("RESOURCE_LIMIT", "Selector dependency byte limit exceeded")
        tree = read_document(package, document)
        elements += sum(1 for _ in tree.iter())
        if elements > 200_000:
            raise EPUBError(
                "RESOURCE_LIMIT", "Selector dependency element limit exceeded"
            )
        if tree.xpath("//processing-instruction()") or any(
            node.tag.rsplit("}", 1)[-1] == "script"
            or any(name.lower().startswith("on") for name in node.attrib)
            for node in tree.iter()
            if isinstance(node.tag, str)
        ):
            issues.append(f"{document}: dynamic document requires review")
        roots.append((document, selectors.ElementWrapper.from_xml_root(tree.getroot())))
    rows = []
    scanned = 0
    checked = 0
    remaining = request.offset
    for rule, address, conditions in selector_rules(rules):
        scanned += 1
        if scanned > 100_000:
            raise EPUBError("RESOURCE_LIMIT", "Selector dependency rule limit exceeded")
        label = css.serialize(rule.prelude).strip()
        if request.selector is not None and request.selector != label:
            continue
        if remaining:
            remaining -= 1
            continue
        if len(rows) == request.limit:
            return QueryResult(
                style_dependencies=rows,
                issues=issues[:100],
                next_offset=request.offset + request.limit,
            )
        complete = False
        rule_issues: list[str] = []
        compiled: list[Any] = []
        if valid and len(label) <= 1000:
            compiled, complete = compile_static(rule.prelude, namespaces)
            if not compiled:
                complete = False
            else:
                try:
                    full = selectors.compile_selector_list(
                        rule.prelude, namespaces=namespaces
                    )
                    if any(item.pseudo_element is not None for item in full):
                        complete = False
                except selectors.SelectorError, RecursionError:
                    complete = False
        if not complete:
            rule_issues.append("Unsupported, dynamic or pseudo-element selector")
        if any(condition.startswith("@scope") for condition in conditions):
            complete = False
            rule_issues.append("Scope condition is not evaluated")
        count = 0
        examples = []
        for document, root in roots if compiled else []:
            for element in root.iter_subtree():
                checked += max(1, len(compiled))
                if checked > 1_000_000:
                    raise EPUBError(
                        "RESOURCE_LIMIT", "Selector dependency match limit exceeded"
                    )
                if not any(item.test(element) for item in compiled):
                    continue
                count += 1
                if len(examples) < 10:
                    node = element.etree_element
                    examples.append(
                        SelectorMatch(
                            resource=document,
                            path=element_path(node),
                            tag=node.tag,
                            id=node.get("id"),
                            classes=node.get("class", "").split(),
                        )
                    )
        status = (
            "partial"
            if issues or not complete
            else "unlinked"
            if not documents
            else "matched"
            if count
            else "unmatched"
        )
        rows.append(
            StyleDependency(
                resource=resource,
                path=request.path,
                rule_path=address,
                selector=label,
                conditions=conditions,
                expected_sha256=digest,
                status=status,
                documents=documents,
                match_count=count,
                examples=examples,
                issues=rule_issues,
            )
        )
    return QueryResult(style_dependencies=rows, issues=issues[:100])
