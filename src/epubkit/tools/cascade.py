from typing import Any
from urllib.parse import urlsplit

from epubkit.book.archive import read_xml
from epubkit.book.package import Package
from epubkit.book.paths import resolve_resource
from epubkit.models import (
    CascadeCandidate,
    CascadeInfo,
    EPUBError,
    MediaContext,
    QueryRequest,
    QueryResult,
    StyleInventoryEntry,
)
from epubkit.tools.content import (
    XHTML,
    element_path,
    eligible,
    locate_element,
    node_sha256,
    read_document,
    slot_digest,
)
from epubkit.tools.css_media import media_matches
from epubkit.tools.css_selectors import (
    compile_static,
    css_uri,
    meaningful,
    namespace_bindings,
    selector_branches,
)
from epubkit.tools.css_values import VariableResolver, shorthand_value, variable_names
from epubkit.tools.styles import (
    css,
    inventory_declarations,
    selectors,
    stylesheet_paths,
)

INHERITED = {
    "color",
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "font-width",
    "line-height",
    "text-align",
    "text-indent",
    "letter-spacing",
    "word-spacing",
}
SUPPORTED = INHERITED | {"background-color", "display"}
FONT_PROPERTIES = {
    "font-family",
    "font-size",
    "font-style",
    "font-weight",
    "font-width",
    "line-height",
}


def canonical_property(name: str) -> str:
    name = name.lower()
    return "font-width" if name == "font-stretch" else name


class CascadeScan:
    def __init__(
        self,
        package: Package,
        resource: str,
        path: list[int],
        prop: str,
        media: MediaContext | None,
    ):
        self.package = package
        self.resource = resource
        self.prop = prop
        self.media = media
        self.tree = read_document(package, resource)
        if sum(1 for _ in self.tree.iter()) > 100_000:
            raise EPUBError("RESOURCE_LIMIT", "Cascade document element limit exceeded")
        node = locate_element(self.tree, path)
        if not eligible(node):
            raise EPUBError("INVALID_TARGET", "Expected an editable XHTML body node")
        wrapper = selectors.ElementWrapper.from_xml_root(self.tree.getroot())
        target = next(
            (item for item in wrapper.iter_subtree() if item.etree_element is node),
            None,
        )
        if target is None:
            raise EPUBError("INVALID_TARGET", "Target is not an XHTML element")
        self.chain = [target, *reversed(target.ancestors)]
        self.paths = stylesheet_paths(package)
        self.issues: list[str] = []
        self.candidates: list[CascadeCandidate] = []
        self.source_order = 0
        self.total_bytes = 0
        self.rule_count = 0
        self.match_checks = 0
        self.layers: dict[str, tuple[int, ...]] = {}
        self.layer_counts: dict[str | None, int] = {}
        self.anonymous_layers = 0
        self.custom: list[CascadeCandidate] = []
        self.resolved_value: str | None = None

    def issue(self, resource: str, message: str) -> None:
        value = f"{resource}: {message}"
        if len(self.issues) < 100 and value not in self.issues:
            self.issues.append(value)

    def local_sheet(self, source: str, href: str) -> str | None:
        try:
            parsed = urlsplit(href)
            if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
                raise ValueError("Unsupported stylesheet URI")
            path = resolve_resource(source, href)
        except EPUBError, ValueError:
            self.issue(source, "Unsupported stylesheet URI")
            return None
        if path not in self.paths:
            self.issue(source, "Missing declared stylesheet")
            return None
        return path

    def declaration_rows(
        self,
        declarations: list[Any],
        *,
        resource: str,
        origin: Any,
        checksum: str,
        path: list[int] | None,
        rule_path: list[int],
        selector: str | None,
    ) -> list[StyleInventoryEntry]:
        return list(
            inventory_declarations(
                declarations,
                self.issues,
                resource=resource,
                origin=origin,
                checksum=checksum,
                path=path,
                rule_path=rule_path,
                selector=selector,
            )
        )

    def add(
        self,
        rows: list[StyleInventoryEntry],
        matches: list[tuple[int, tuple[int, int, int, int]]],
        layer: str | None = None,
    ) -> None:
        for row in rows:
            self.source_order += 1
            if self.source_order > 100_000:
                raise EPUBError("RESOURCE_LIMIT", "Cascade declaration limit exceeded")
            if not matches:
                continue
            custom = row.property.startswith("--")
            name = row.property if custom else canonical_property(row.property)
            shorthand = (
                name == "all"
                or (name == "font" and self.prop in FONT_PROPERTIES)
                or (name == "background" and self.prop == "background-color")
            )
            if not custom and not shorthand and name != self.prop:
                continue
            effective = None
            if shorthand and not variable_names(
                css.parse_component_value_list(row.value)
            ):
                effective = shorthand_value(name, self.prop, row.value)
                if effective is None:
                    self.issue(row.resource, f"Shorthand {name} can affect {self.prop}")
                    continue
            collection = self.custom if custom else self.candidates
            for depth, specificity in matches:
                collection.append(
                    CascadeCandidate(
                        declaration=row,
                        matched_path=element_path(self.chain[depth].etree_element),
                        specificity=specificity,
                        source_order=self.source_order,
                        inheritance_depth=depth,
                        layer=layer,
                        effective_value=effective,
                    )
                )
                if len(self.custom) + len(self.candidates) > 100_000:
                    raise EPUBError(
                        "RESOURCE_LIMIT", "Cascade candidate limit exceeded"
                    )

    def external(
        self,
        resource: str,
        stack: tuple[str, ...],
        layer: str | None = None,
        conditions: tuple[str, ...] = (),
    ) -> None:
        if resource in stack or len(stack) >= 32:
            self.issue(resource, "Cyclic or excessively deep CSS import")
            return
        data = read_xml(self.package.archive, resource)
        self.total_bytes += len(data)
        if self.total_bytes > 128 * 1024**2:
            raise EPUBError("RESOURCE_LIMIT", "Cascade stylesheet byte limit exceeded")
        rules, _ = css.parse_stylesheet_bytes(data)
        self.rules(
            rules,
            resource=resource,
            origin="external",
            checksum=slot_digest(css.serialize(rules)),
            path=None,
            stack=(*stack, resource),
            layer=layer,
            conditions=conditions,
        )

    def register_layer(self, names: list[str], parent: str | None) -> str:
        for name in names:
            label = name if parent is None else parent + "." + name
            if label not in self.layers:
                count = self.layer_counts.get(parent, 0)
                order = () if parent is None else self.layers[parent]
                self.layers[label] = (*order, count)
                self.layer_counts[parent] = count + 1
                if len(self.layers) > 10_000:
                    raise EPUBError("RESOURCE_LIMIT", "Cascade layer limit exceeded")
            parent = label
        assert parent is not None
        return parent

    def register_layers(
        self, tokens: list[Any], parent: str | None, *, anonymous: bool
    ) -> list[str] | None:
        if not meaningful(tokens):
            if not anonymous:
                return None
            self.anonymous_layers += 1
            return [
                self.register_layer([f"<anonymous:{self.anonymous_layers}>"], parent)
            ]
        branches = selector_branches(tokens)
        names: list[list[str]] = []
        for branch in branches:
            parts = meaningful(branch)
            if not parts or len(parts) % 2 == 0:
                return None
            path = []
            for index, token in enumerate(parts):
                if index % 2:
                    if token.type != "literal" or token.value != ".":
                        return None
                    continue
                if token.type != "ident" or token.lower_value in {
                    "initial",
                    "inherit",
                    "unset",
                    "revert",
                    "revert-layer",
                    "default",
                }:
                    return None
                path.append(css.serialize([token]))
            names.append(path)
        return [self.register_layer(path, parent) for path in names]

    def font_face(
        self,
        rule: Any,
        resource: str,
        path: list[int] | None,
        address: tuple[int, ...],
        conditions: tuple[str, ...],
    ) -> None:
        pass

    def rules(
        self,
        rules: list[Any],
        *,
        resource: str,
        origin: Any,
        checksum: str,
        path: list[int] | None,
        stack: tuple[str, ...],
        namespaces: dict[str | None, str] | None = None,
        prefix: tuple[int, ...] = (),
        conditions: tuple[str, ...] = (),
        layer: str | None = None,
    ) -> None:
        if len(prefix) > 32:
            raise EPUBError("RESOURCE_LIMIT", "Cascade nesting exceeds limit")
        if namespaces is None:
            namespaces, valid = namespace_bindings(rules)
            if not valid:
                self.issue(resource, "Invalid or unsupported CSS namespace")
                return
        for index, rule in enumerate(rules):
            address = (*prefix, index)
            self.rule_count += 1
            if self.rule_count > 100_000:
                raise EPUBError("RESOURCE_LIMIT", "Cascade rule limit exceeded")
            if rule.type in {"whitespace", "comment"}:
                continue
            if rule.type == "at-rule":
                name = rule.lower_at_keyword
                if name == "font-face":
                    self.font_face(rule, resource, path, address, conditions)
                    continue
                if name in {"charset", "page", "counter-style"}:
                    continue
                if name == "namespace" and not prefix:
                    continue
                if name == "layer":
                    branches = selector_branches(rule.prelude)
                    if rule.content is not None and len(branches) != 1:
                        self.issue(resource, "Invalid cascade layer block")
                        continue
                    names = self.register_layers(
                        rule.prelude, layer, anonymous=rule.content is not None
                    )
                    if names is None:
                        self.issue(resource, "Unsupported cascade layer name")
                        continue
                    if rule.content is not None:
                        self.rules(
                            css.parse_rule_list(rule.content),
                            resource=resource,
                            origin=origin,
                            checksum=checksum,
                            path=path,
                            stack=stack,
                            namespaces=namespaces,
                            prefix=address,
                            conditions=(*conditions, "@layer " + names[0]),
                            layer=names[0],
                        )
                    continue
                if name == "media" and rule.content is not None:
                    condition = css.serialize(rule.prelude).strip()
                    active = (
                        media_matches(rule.prelude, self.media) if condition else None
                    )
                    if active is None:
                        self.issue(resource, f"Unevaluated @media {condition[:100]}")
                    elif active:
                        self.rules(
                            css.parse_rule_list(rule.content),
                            resource=resource,
                            origin=origin,
                            checksum=checksum,
                            path=path,
                            stack=stack,
                            namespaces=namespaces,
                            prefix=address,
                            conditions=(*conditions, "@media " + condition),
                            layer=layer,
                        )
                    continue
                if name == "import" and rule.content is None and not prefix:
                    tokens = meaningful(rule.prelude)
                    href = css_uri(tokens[0]) if tokens else None
                    rest = tokens[1:]
                    layer_tokens = None
                    if (
                        rest
                        and rest[0].type == "ident"
                        and rest[0].lower_value == "layer"
                    ):
                        layer_tokens = []
                        rest = rest[1:]
                    elif (
                        rest
                        and rest[0].type == "function"
                        and rest[0].lower_name == "layer"
                    ):
                        layer_tokens = rest[0].arguments
                        rest = rest[1:]
                        if not meaningful(layer_tokens):
                            self.issue(resource, "Invalid CSS import layer")
                            continue
                    active = media_matches(rest, self.media)
                    if layer_tokens is not None and rest:
                        self.issue(
                            resource, "Conditional import layer order requires review"
                        )
                    if href is None or active is None:
                        self.issue(resource, "Conditional or unsupported CSS import")
                    elif active:
                        imported_layer = layer
                        imported_conditions = conditions
                        if layer_tokens is not None:
                            if len(selector_branches(layer_tokens)) != 1:
                                self.issue(resource, "Invalid CSS import layer")
                                continue
                            names = self.register_layers(
                                layer_tokens, layer, anonymous=True
                            )
                            if names is None:
                                self.issue(resource, "Unsupported CSS import layer")
                                continue
                            imported_layer = names[0]
                            imported_conditions = (*conditions, "@layer " + names[0])
                        if rest:
                            imported_conditions = (
                                *imported_conditions,
                                "@media " + css.serialize(rest).strip(),
                            )
                        if target := self.local_sheet(resource, href):
                            self.external(
                                target, stack, imported_layer, imported_conditions
                            )
                    continue
                self.issue(resource, f"Unevaluated @{name} rule")
                continue
            if rule.type != "qualified-rule":
                self.issue(resource, "Unsupported stylesheet rule")
                continue
            selector = css.serialize(rule.prelude).strip()
            if len(selector) > 1000:
                self.issue(resource, "Selector exceeds analysis length limit")
                continue
            compiled, complete = compile_static(rule.prelude, namespaces)
            if not complete:
                self.issue(resource, "Unsupported or dynamic selector branch")
            if not compiled:
                continue
            self.match_checks += len(compiled) * len(self.chain)
            if self.match_checks > 100_000:
                raise EPUBError(
                    "RESOURCE_LIMIT", "Cascade selector match limit exceeded"
                )
            matches = []
            for depth, element in enumerate(self.chain):
                matched = [
                    item.specificity
                    for item in compiled
                    if item.pseudo_element is None and item.test(element)
                ]
                if matched:
                    matches.append((depth, (0, *max(matched))))
            if not matches:
                continue
            rows = self.declaration_rows(
                css.parse_declaration_list(rule.content),
                resource=resource,
                origin=origin,
                checksum=checksum,
                path=path,
                rule_path=list(address),
                selector=selector,
            )
            for row in rows:
                row.conditions = list(conditions)
            self.add(rows, matches, layer)

    def run(self) -> None:
        if self.tree.xpath("//processing-instruction()"):
            self.issue(self.resource, "XML processing instructions are not analyzed")
        if any(
            node.get("{http://www.w3.org/XML/1998/namespace}base") is not None
            or node.tag == XHTML + "base"
            for node in self.tree.iter()
            if isinstance(node.tag, str)
        ):
            self.issue(self.resource, "Base URI changes require separate analysis")
            return
        for node in self.tree.iter():
            if not isinstance(node.tag, str):
                continue
            if node.tag == XHTML + "script" or any(
                name.lower().startswith("on") for name in node.attrib
            ):
                self.issue(self.resource, "Scripted document may change styles")
            if node.tag not in {XHTML + "link", XHTML + "style"}:
                if node.tag.rsplit("}", 1)[-1] == "style":
                    self.issue(self.resource, "Foreign namespace stylesheet")
                continue
            if (
                node.tag == XHTML + "link"
                and "stylesheet" not in node.get("rel", "").lower().split()
            ):
                continue
            if (
                node.get("type", "").strip().lower() not in {"", "text/css"}
                or node.get("title") is not None
                or node.get("disabled") is not None
            ):
                self.issue(self.resource, "Conditional or alternate stylesheet")
                continue
            active = media_matches(
                css.parse_component_value_list(node.get("media", "")), self.media
            )
            if active is None:
                self.issue(self.resource, "Unevaluated stylesheet media condition")
                continue
            if not active:
                continue
            if node.tag == XHTML + "link":
                if node.get("rel", "").lower().split() != ["stylesheet"]:
                    self.issue(self.resource, "Alternate stylesheet")
                    continue
                if target := self.local_sheet(self.resource, node.get("href", "")):
                    self.external(target, ())
            else:
                self.rules(
                    css.parse_stylesheet(node.text or ""),
                    resource=self.resource,
                    origin="embedded",
                    checksum=node_sha256(node),
                    path=element_path(node),
                    stack=(),
                )
        for depth, element in enumerate(self.chain):
            node = element.etree_element
            if node.get("style") is not None:
                rows = self.declaration_rows(
                    css.parse_declaration_list(node.get("style")),
                    resource=self.resource,
                    origin="inline",
                    checksum=node_sha256(node),
                    path=element_path(node),
                    rule_path=[],
                    selector=None,
                )
                self.add(rows, [(depth, (1, 0, 0, 0))])

    def layer_priority(self, row: CascadeCandidate) -> tuple[int, ...]:
        order = () if row.layer is None else self.layers[row.layer]
        if row.declaration.important:
            return tuple(-index for index in order) + (-10_001,)
        return (*order, self.layer_counts.get(row.layer, 0))

    def priority(self, row: CascadeCandidate) -> tuple[Any, ...]:
        return (
            -row.inheritance_depth,
            row.declaration.important,
            row.specificity[0],
            self.layer_priority(row),
            row.specificity,
            row.source_order,
        )

    def ranked(self) -> list[CascadeCandidate]:
        return sorted(self.candidates, key=self.priority, reverse=True)

    def variables_at(self, depth: int) -> VariableResolver:
        groups: dict[int, dict[str, str]] = {}
        for row in sorted(self.custom, key=self.priority, reverse=True):
            values = groups.setdefault(row.inheritance_depth, {})
            values.setdefault(row.declaration.property, row.declaration.value)
        inherited: dict[str, list[Any] | None] = {}
        resolver = VariableResolver({}, inherited)
        for index in range(len(self.chain) - 1, depth - 1, -1):
            local = groups.get(index, {})
            if len(local.keys() | inherited.keys()) > 512:
                raise EPUBError("RESOURCE_LIMIT", "CSS custom property limit exceeded")
            if any(
                value.lower().strip() in {"revert", "revert-layer"}
                for value in local.values()
            ):
                self.issue(
                    self.resource, "Custom property cascade rollback is unresolved"
                )
            resolver = VariableResolver(local, inherited)
            inherited = resolver.environment()
        return resolver

    def candidate_value(self, row: CascadeCandidate) -> str | None:
        value = row.effective_value or row.declaration.value
        tokens = css.parse_component_value_list(value)
        if variable_names(tokens):
            resolver = self.variables_at(row.inheritance_depth)
            expanded = resolver.expand(tokens)
            if expanded is None:
                self.issue(
                    row.declaration.resource, "CSS variable substitution is unresolved"
                )
                return None
            value = css.serialize(expanded).strip()
            if len(value) > 100_000:
                raise EPUBError("RESOURCE_LIMIT", "CSS expanded value exceeds limit")
        if (
            canonical_property(row.declaration.property) != self.prop
            and row.effective_value is None
        ):
            value = shorthand_value(row.declaration.property.lower(), self.prop, value)
            if value is None:
                self.issue(
                    row.declaration.resource, "Resolved shorthand is unsupported"
                )
        return value

    def winner(self, ranked: list[CascadeCandidate]) -> CascadeCandidate | None:
        inherited = self.prop in INHERITED
        force_inherit = False
        for depth in range(len(self.chain)):
            if depth and not (inherited or force_inherit):
                return None
            force_inherit = False
            row = next(
                (item for item in ranked if item.inheritance_depth == depth), None
            )
            if row is None:
                if not inherited:
                    return None
                continue
            candidate = self.candidate_value(row)
            if candidate is None:
                return row
            self.resolved_value = candidate
            value = candidate.strip().lower()
            if value == "inherit" or (value == "unset" and inherited):
                self.resolved_value = None
                force_inherit = True
                continue
            if "var(" in value or "env(" in value:
                self.issue(
                    row.declaration.resource, "Computed value dependency is unresolved"
                )
            if value in {"revert", "revert-layer"}:
                self.issue(
                    row.declaration.resource, "Cascade origin rollback is unresolved"
                )
            return row
        return None

    def info(self, winner: CascadeCandidate | None) -> CascadeInfo:
        return CascadeInfo(
            property=self.prop,
            inherited=self.prop in INHERITED,
            status=(
                "partial"
                if self.issues
                else "authored_candidate"
                if winner
                else "unspecified"
            ),
            winner=winner,
            media_context=self.media,
            layer_order=list(self.layers),
            resolved_value=self.resolved_value,
        )


def query_cascade(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource is None or request.path is None:
        raise EPUBError("INVALID_QUERY", "Cascade requires a resource and element path")
    prop = canonical_property(request.style_property or "")
    if prop not in SUPPORTED:
        raise EPUBError("INVALID_QUERY", "Unsupported static cascade property")
    if request.resource not in {doc.resource for doc in package.documents()}:
        raise EPUBError("INVALID_TARGET", "Expected a declared XHTML document")
    scan = CascadeScan(
        package, request.resource, request.path, prop, request.media_context
    )
    scan.run()
    ranked = scan.ranked()
    winner = scan.winner(ranked)
    end = request.offset + request.limit
    return QueryResult(
        cascade=scan.info(winner),
        cascade_candidates=ranked[request.offset : end],
        next_offset=end if end < len(ranked) else None,
        issues=scan.issues,
    )
