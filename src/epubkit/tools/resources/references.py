import posixpath
import re
from collections.abc import Callable, Iterator
from dataclasses import InitVar, dataclass, field
from typing import Any, Literal
from urllib.parse import SplitResult, quote, unquote, urlsplit

lazy from tinycss2 import serializer as css_serializer

from epubkit import models
from epubkit.book import package as opf
from epubkit.book import paths
from epubkit.book.archive import check_name, has_member, member_digest, read_xml
from epubkit.book.package import Package
from epubkit.models import Change, EPUBError, QueryRequest, QueryResult
from epubkit.models.base import name_set, reject_if, require_target_digest
from epubkit.models.query import ReferenceStatus
from epubkit.tools.css.syntax import (
    REFERENCE_GROUPS,
    css,
    css_uri,
    grouping_rule,
    meaningful,
    parse_declarations,
    parse_rules,
    replace_rule_content,
    stylesheet_bytes,
)

SELECTOR_FUNCTIONS: dict[str, Literal["list", "nth"]] = {
    "is": "list",
    "not": "list",
    "where": "list",
    "has": "list",
    "nth-child": "nth",
    "nth-last-child": "nth",
}
XHTML = "http://www.w3.org/1999/xhtml"
SVG = "http://www.w3.org/2000/svg"
XLINK = "{http://www.w3.org/1999/xlink}href"
XML_MEDIA = {"application/xhtml+xml", "image/svg+xml", "application/x-dtbncx+xml"}
PASSIVE_MEDIA = opf.IMAGE_MEDIA | opf.FONT_MEDIA
URI_ATTRIBUTES = name_set(
    "href src data poster longdesc cite background action formaction profile usemap "
    "manifest icon classid codebase archive code lowsrc dynsrc altimg definitionURL"
) | {XLINK}
DYNAMIC_ELEMENTS = name_set(
    "script iframe embed object foreignObject animate set animateMotion animateTransform"
)
UNSUPPORTED_ATTRIBUTES = name_set("srcset imagesrcset ping srcdoc http-equiv")
KNOWN_NAMESPACES = {
    XHTML,
    SVG,
    "http://www.w3.org/1998/Math/MathML",
    "http://www.idpf.org/2007/opf",
    "http://purl.org/dc/elements/1.1/",
    "http://www.daisy.org/z3986/2005/ncx/",
}
MAX_REFERENCES = 100_000
MAX_SCAN_BYTES = 128 * 1024**2
MAX_ISSUES = 200
XHTML_IDREF_ATTRIBUTES = {"for", "form", "headers", "itemref", "list"}


type Relocator = Callable[[str, str, str, str, str | None, Any], str]
IDREF_ATTRIBUTES = opf.ARIA_IDREF_ATTRIBUTES | XHTML_IDREF_ATTRIBUTES
SAFE_SELECTOR_ATTRIBUTES = name_set(
    "class lang dir role type rel media title alt aria-label aria-hidden aria-level "
    "aria-expanded aria-current aria-description aria-roledescription"
)


PRESENCE_ATTRIBUTES = (
    SAFE_SELECTOR_ATTRIBUTES | URI_ATTRIBUTES | IDREF_ATTRIBUTES | {"id", "epub:type"}
)
DYNAMIC_FUNCTIONS = name_set("image-set -webkit-image-set image src attr var")


def independent_attribute_selector(
    tokens: list[Any], namespaces: dict[str, str] | None = None
) -> bool:
    parts = meaningful(tokens)
    if (
        len(parts) >= 3
        and parts[0].type == "ident"
        and parts[1].type == "literal"
        and parts[1].value == "|"
        and parts[2].type == "ident"
    ):
        namespace = (namespaces or {}).get(parts[0].value)
        if (namespace, parts[2].value) not in {
            ("http://www.idpf.org/2007/ops", "type"),
            ("http://www.w3.org/XML/1998/namespace", "lang"),
        }:
            return False
        parts = parts[2:]
    if not parts or parts[0].type != "ident":
        return False
    attribute = parts[0].value.lower()
    if len(parts) == 1:
        return attribute in PRESENCE_ATTRIBUTES
    if attribute not in SAFE_SELECTOR_ATTRIBUTES | {"epub:type"}:
        return False
    if (
        len(parts) not in {3, 4}
        or parts[1].type != "literal"
        or parts[1].value not in {"=", "~=", "|=", "^=", "$=", "*="}
        or parts[2].type not in {"ident", "string"}
    ):
        return False
    return len(parts) == 3 or (parts[3].type == "ident" and parts[3].value.lower() in {"i", "s"})


type SelectorOwners = dict[str, tuple[str, bool]]


@dataclass(slots=True)
class StylesheetScope:
    tracked_ids: frozenset[str] = frozenset()
    links: dict[str, list[str]] = field(default_factory=dict)
    candidates: set[str] = field(default_factory=set)
    matching_documents: set[str] = field(default_factory=set)

    def resolve(self, owner: str, documents: set[str], counts: dict[str, int]) -> SelectorOwners:
        applicable = {owner}
        conflicts = self.matching_documents - {owner}
        dependents: dict[str, list[str]] = {}
        ready = list(documents)
        remaining = {}
        for target, sources in self.links.items():
            if counts[target] != len(sources) + 1:
                continue
            remaining[target] = len(sources)
            for source in sources:
                dependents.setdefault(source, []).append(target)
        while ready:
            source = ready.pop()
            for target in dependents.get(source, []):
                remaining[target] -= 1
                if remaining[target] == 0:
                    if not applicable.isdisjoint(self.links[target]):
                        applicable.add(target)
                    if not conflicts.isdisjoint(self.links[target]):
                        conflicts.add(target)
                    ready.append(target)
        return {path: (owner, path in conflicts) for path in self.candidates & applicable}


class ReferencePages:
    def __init__(self, requests: list[QueryRequest]) -> None:
        self.total = 0
        self.windows: list[tuple[int, int, list[models.ReferenceInfo]]] = [
            (page.offset, 0 if page.count_only else page.offset + page.limit, [])
            for page in requests
        ]

    def add(
        self,
        source: str,
        attribute: str,
        href: str,
        target: str | None,
        fragment: str | None,
        status: ReferenceStatus,
    ) -> None:
        for start, end, rows in self.windows:
            if start <= self.total < end:
                rows.append(
                    models.ReferenceInfo(
                        source=source,
                        attribute=attribute,
                        href=href,
                        target=target,
                        fragment=fragment,
                        status=status,
                    )
                )
        self.total += 1

    def results(self, issues: list[str]) -> list[QueryResult]:
        return [
            QueryResult(
                references=rows,
                issues=issues,
                next_offset=end if 0 < end < self.total else None,
                total=self.total,
                coverage_complete=not issues,
            )
            for _, end, rows in self.windows
        ]


@dataclass(eq=False)
class ReferenceScan:
    package: Package
    rewrite: models.ResourceRename | models.AnchorRename | Relocator | None = None
    count_targets: InitVar[set[str] | None] = None
    external_selectors: SelectorOwners = field(default_factory=dict)
    xml_trees: dict[str, Any] = field(default_factory=dict)
    virtual_resources: set[str] = field(default_factory=set)
    scope: StylesheetScope | None = None
    relocating_ids: InitVar[set[str] | None] = None
    pages: dict[str | None, ReferencePages] | None = None
    inventory: list[models.ResourceInfo] | None = None

    def __post_init__(
        self, count_targets: set[str] | None, relocating_ids: set[str] | None
    ) -> None:
        anchor = self.rewrite if isinstance(self.rewrite, models.AnchorRename) else None
        self.anchor = anchor
        self.anchor_ids = {anchor.expected_id, anchor.value} if anchor is not None else set()
        self.affected_ids = relocating_ids or self.anchor_ids
        self.stylesheet_resources: set[str] = set()
        self.anchor_found = False
        self.counts = dict.fromkeys(count_targets or (), 0)
        self.count = self.scanned_count = 0
        self.issues: list[str] = []
        self.overlay: dict[str, bytes] = {}
        self.changed_trees: set[str] = set()

    def issue(self, source: str, reason: str) -> None:
        message = f"{source}: {reason}"
        if len(self.issues) < MAX_ISSUES and message not in self.issues:
            self.issues.append(message)

    def require_complete(
        self,
        message: str,
        *,
        complete: bool = True,
        code: str = "INCOMPLETE_REFERENCES",
        total: int | None = None,
    ) -> None:
        if self.issues or not complete:
            details: dict[str, object] = {"issues": self.issues}
            if total is not None:
                details.update(total=total, coverage_complete=not self.issues)
            raise EPUBError(code, message, details)

    def hyperlink(self, source: str, attribute: str, parsed: SplitResult, origin: Any) -> bool:
        if origin is None or attribute != "href":
            return False
        if origin.tag == f"{{{XHTML}}}a":
            return paths.is_http_link(parsed) or (
                parsed.scheme in {"mailto", "tel"} and bool(parsed.path) and not parsed.netloc
            )
        return (
            source == self.package.path
            and origin.tag == "{http://www.idpf.org/2007/opf}link"
            and origin.getparent() is self.package.metadata
            and paths.is_http_link(parsed)
        )

    def uri(
        self,
        source: str,
        attribute: str,
        href: str,
        *,
        selector_owner: str | None = None,
        link_rel: list[str] | None = None,
        origin: Any = None,
    ) -> str:
        target = None
        fragment = None
        decoded_fragment = None
        status: ReferenceStatus = "unsupported"
        parsed = None
        stylesheet = link_rel and "stylesheet" in link_rel
        try:
            parsed = urlsplit(href)
            if stylesheet and (parsed.scheme or parsed.netloc):
                self.issue(source, "External stylesheet")
            if paths.UNSAFE_HREF.search(href):
                raise ValueError("Whitespace or control character")
            fragment = parsed.fragment or None
            if parsed.scheme or parsed.netloc:
                status = "external"
                if not self.hyperlink(source, attribute, parsed, origin):
                    self.issue(source, "External or embedded URI is unsupported")
                if attribute == "css.import":
                    self.issue(source, "External CSS import")
                if parsed.scheme.lower() == "data" and not href.lower().startswith(
                    ("data:image/png;", "data:image/jpeg;", "data:image/gif;", "data:image/webp;")
                ):
                    self.issue(source, "Unscanned embedded data URI")
                if parsed.scheme.lower() not in {"http", "https", "mailto", "tel", "data", ""}:
                    self.issue(source, "Unsupported external URI scheme")
            else:
                if parsed.query:
                    raise ValueError("Unsupported local URI query")
                if fragment is not None:
                    decoded_fragment = paths.decode_fragment(fragment)
                if parsed.path:
                    target = paths.resolve_resource(source, parsed.path)
                else:
                    target = selector_owner or source
                exists = target in self.virtual_resources or has_member(
                    self.package.archive, target, file_only=True
                )
                status = "local" if exists else "missing"
                if status == "missing":
                    self.issue(source, f"Missing local resource: {target}")
        except EPUBError, ValueError:
            if stylesheet and parsed is None:
                self.issue(source, "Malformed stylesheet URI")
            self.issue(source, f"Unsupported URI in {attribute}")
        if target is not None and target in self.counts and status == "local":
            self.counts[target] += 1
            stylesheet_link = (
                link_rel == ["stylesheet"]
                and attribute == "href"
                and origin.tag == f"{{{XHTML}}}link"
            )
            if self.scope and (stylesheet_link or attribute == "css.import") and fragment is None:
                self.scope.links.setdefault(target, []).append(source)
        self.scanned_count += 1
        if self.scanned_count > MAX_REFERENCES:
            raise EPUBError("RESOURCE_LIMIT", "Reference count exceeds limit")
        if self.pages is not None:
            if (page := self.pages.get(None)) is not None:
                page.add(source, attribute, href, target, fragment, status)
            if target is not None and (page := self.pages.get(target)) is not None:
                page.add(source, attribute, href, target, fragment, status)
        rewrite = self.rewrite
        if rewrite is None or status != "local" or target is None or parsed is None:
            return href
        if isinstance(rewrite, models.ResourceRename):
            moving_target = target == rewrite.resource
            moving_source = source == rewrite.resource
            self.count += moving_target
            if moving_target or moving_source:
                new_source = rewrite.destination if moving_source else source
                new_target = rewrite.destination if moving_target else target
                if parsed.path or new_source != new_target:
                    return paths.relative_href(new_source, new_target) + href[len(parsed.path) :]
            return href
        if (
            attribute == "css.url"
            and target == source
            and source in self.stylesheet_resources
            and decoded_fragment in self.affected_ids
        ):
            self.issue(source, "External CSS fragment has uncertain document scope")
        if isinstance(rewrite, models.AnchorRename):
            if target == rewrite.resource and decoded_fragment is not None:
                if decoded_fragment.startswith("epubcfi("):
                    self.issue(source, "CFI fragment requires explicit anchor analysis")
                if decoded_fragment == rewrite.expected_id:
                    self.count += 1
                    return href.rsplit("#", 1)[0] + "#" + quote(rewrite.value, safe="-._~")
            return href
        if (
            source == self.package.path
            and attribute == "href"
            and origin is not None
            and origin.tag == "{http://www.idpf.org/2007/opf}item"
        ):
            return href
        return rewrite(source, attribute, href, target, fragment, origin)

    def idrefs(self, source: str, attribute: str, value: str, origin: Any) -> str:
        parts = re.split(r"([ \t\r\n]+)", value)
        for index in range(0, len(parts), 2):
            if not parts[index]:
                continue
            href = "#" + quote(parts[index], safe="-._~")
            new = self.uri(source, attribute, href, origin=origin)
            if new != href:
                parts[index] = unquote(new[1:], errors="strict")
        return "".join(parts)

    def css_identifier(self, source: str, value: str) -> Any:
        if self.scope is not None and source in self.counts:
            self.scope.candidates.add(source)
            return None
        owner, conflict = self.external_selectors.get(source, (source, False))
        if conflict and value in self.anchor_ids:
            self.issue(source, "Shared CSS selector has another document ID")
        anchor = self.anchor
        if (
            anchor
            and owner == anchor.resource
            and value == anchor.value
            and value != anchor.expected_id
        ):
            self.issue(source, "CSS selector already uses destination ID")
        href = "#" + quote(value, safe="-._~")
        new = self.uri(source, "css.id-selector", href, selector_owner=owner)
        if new == href:
            return None
        identifier = css_serializer.serialize_identifier(unquote(new[1:], errors="strict"))
        return css.parse_one_component_value("#" + identifier)

    def css_tokens(
        self,
        source: str,
        tokens: list[Any],
        depth: int = 0,
        *,
        selector: Literal["list", "nth"] | None = None,
        import_pending: bool = False,
        color_value: bool = False,
        namespaces: dict[str, str] | None = None,
        origin: Any = None,
    ) -> bool:
        if depth > 64:
            self.issue(source, "CSS nesting exceeds scan limit")
            return False
        changed = False
        for index, token in enumerate(tokens):
            kind = token.type
            if selector == "nth" and kind == "ident" and token.lower_value == "of":
                selector = "list"
            if kind == "hash":
                if selector == "list" and token.is_identifier:
                    if (replacement := self.css_identifier(source, token.value)) is not None:
                        tokens[index] = replacement
                        changed = True
                elif token.value in self.anchor_ids:
                    self.issue(source, "CSS hash may depend on renamed anchor")
            if kind in {"whitespace", "comment"}:
                continue
            if kind == "error":
                self.issue(source, "CSS parse error")
            if kind == "at-keyword":
                import_pending = token.lower_value == "import"
                if token.lower_value == "namespace":
                    self.issue(source, "Nested CSS namespace rule")
                continue
            function = token.lower_name if kind == "function" else None
            if kind == "url" or function == "url" or (kind == "string" and import_pending):
                old = css_uri(token)
                if old is None:
                    self.issue(source, "Unsupported CSS url() form")
                else:
                    new = self.uri(
                        source, "css.import" if import_pending else "css.url", old, origin=origin
                    )
                    if new != old:
                        quoted = '"' + css_serializer.serialize_string_value(new) + '"'
                        replacement = quoted if kind == "string" else "url(" + quoted + ")"
                        tokens[index] = css.parse_one_component_value(replacement)
                        changed = True
            elif kind in {"function", "[] block", "{} block", "() block"}:
                if function in DYNAMIC_FUNCTIONS and not (color_value and function == "var"):
                    self.issue(source, f"Unsupported dynamic or string CSS reference: {function}")
                if kind == "[] block" and not independent_attribute_selector(
                    token.content, namespaces
                ):
                    attribute = css.serialize(token.content)[:160]
                    self.issue(
                        source, f"CSS attribute selector may depend on resource URI: {attribute}"
                    )
                changed |= self.css_tokens(
                    source,
                    token.arguments if function is not None else token.content,
                    depth + 1,
                    selector=SELECTOR_FUNCTIONS.get(function)
                    if selector == "list" and function
                    else None,
                    color_value=color_value and function is not None,
                    namespaces=namespaces,
                    origin=origin,
                )
            elif import_pending:
                self.issue(source, "Unsupported CSS import")
            import_pending = False
        return changed

    def declaration_tokens(
        self,
        source: str,
        tokens: list[Any],
        *,
        namespaces: dict[str, str] | None = None,
        origin: Any = None,
    ) -> bool:
        declarations = parse_declarations(tokens, skip_whitespace=True, skip_comments=True)
        if any(item.type != "declaration" for item in declarations):
            return self.css_tokens(source, tokens, namespaces=namespaces, origin=origin)
        changed = False
        start = 0
        for end in range(len(tokens) + 1):
            if end < len(tokens) and not (
                tokens[end].type == "literal" and tokens[end].value == ";"
            ):
                continue
            segment = tokens[start:end]
            parts = meaningful(segment)
            name = parts[0].lower_value if parts and parts[0].type == "ident" else None
            color = name in {"color", "background-color"}
            if self.css_tokens(
                source, segment, color_value=color, namespaces=namespaces, origin=origin
            ):
                tokens[start:end] = segment
                changed = True
            start = end + 1
        return changed

    def stylesheet_rules(
        self,
        source: str,
        rules: list[Any],
        local_selectors: bool,
        namespaces: dict[str, str] | None = None,
        depth: int = 0,
    ) -> bool:
        if depth > 64:
            self.issue(source, "CSS nesting exceeds scan limit")
            return False
        namespaces = dict(namespaces or {})
        changed = False
        for rule in rules:
            if rule.type == "error":
                self.issue(source, "CSS parse error")
            elif rule.type in {"at-rule", "qualified-rule"}:
                keyword = rule.lower_at_keyword if rule.type == "at-rule" else None
                if keyword == "namespace":
                    parts = meaningful(rule.prelude)
                    if len(parts) == 2 and parts[0].type == "ident":
                        uri = css_uri(parts[1])
                        if uri is not None:
                            namespaces[parts[0].value] = uri
                    continue
                changed |= self.css_tokens(
                    source,
                    rule.prelude,
                    namespaces=namespaces,
                    import_pending=keyword == "import",
                    selector="list" if local_selectors and rule.type == "qualified-rule" else None,
                )
                if rule.content is None:
                    continue
                if not grouping_rule(rule, REFERENCE_GROUPS):
                    changed |= self.declaration_tokens(source, rule.content, namespaces=namespaces)
                    continue
                nested = parse_rules(rule.content)
                if self.stylesheet_rules(source, nested, local_selectors, namespaces, depth + 1):
                    replace_rule_content(rule, nested)
                    changed = True
        return changed

    def stylesheet(self, source: str, data: bytes) -> None:
        if self.affected_ids:
            self.stylesheet_resources.add(source)
        rules, encoding = css.parse_stylesheet_bytes(data)
        if self.stylesheet_rules(
            source, rules, self.scope is not None or source in self.external_selectors
        ):
            if encoding.name != "utf-8":
                self.issue(source, "Only UTF-8 stylesheets can be rewritten")
                return
            self.overlay[source] = stylesheet_bytes(rules, bom=data.startswith(b"\xef\xbb\xbf"))

    def embedded_stylesheet(self, source: str, value: str) -> str:
        rules = css.parse_stylesheet(value)
        if self.stylesheet_rules(source, rules, True):
            return css.serialize(rules)
        return value

    def inline_css(self, source: str, value: str, origin: Any = None) -> str:
        tokens = css.parse_component_value_list(value)
        if self.declaration_tokens(source, tokens, origin=origin):
            return css.serialize(tokens)
        return value

    def xml(self, source: str, tree: Any) -> bool:
        if tree.xpath("boolean(//processing-instruction())"):
            self.issue(source, "XML processing instructions are not analyzed")
        if tree.xpath("boolean(//*[@xml:base])"):
            self.issue(source, "xml:base is not supported")
            return False
        if tree.xpath("boolean(//h:base)", namespaces={"h": XHTML}):
            self.issue(source, "HTML base element is not supported")
            return False
        changed = False
        anchor = self.anchor if self.anchor and source == self.anchor.resource else None
        if anchor:
            old, new = anchor.expected_id, anchor.value
            matches = tree.xpath("//*[@id=$value or @xml:id=$value]", value=old)
            if (
                len(matches) != 1
                or matches[0].get("id") != old
                or matches[0].get("{http://www.w3.org/XML/1998/namespace}id") is not None
            ):
                raise EPUBError("STALE_TARGET", "Expected one plain XHTML ID")
            if old != new and tree.xpath("boolean(//*[@id=$value or @xml:id=$value])", value=new):
                raise EPUBError("DUPLICATE_ID", "Anchor destination already exists")
            if not matches[0].tag.startswith(f"{{{XHTML}}}"):
                raise EPUBError("UNSUPPORTED_TARGET", "Anchor must be an XHTML element")
            matches[0].set("id", new)
            self.anchor_found = True
            changed = old != new
        tag = namespace = name = ""
        for node in tree.iter("*"):
            if node.tag != tag:
                tag = node.tag
                namespace, _, name = tag.removeprefix("{").partition("}")
            if namespace not in KNOWN_NAMESPACES:
                self.issue(source, "Unknown XML namespace")
            if name in DYNAMIC_ELEMENTS:
                self.issue(source, f"Unsupported dynamic XML element: {name}")
            if name == "style" and namespace in {XHTML, SVG}:
                if len(node):
                    self.issue(source, "Mixed style element")
                elif node.text:
                    new = self.embedded_stylesheet(source, node.text)
                    if new != node.text:
                        node.text = new
                        changed = True
            for attribute, value in node.items():
                if (
                    self.scope is not None
                    and value in self.scope.tracked_ids
                    and attribute in {"id", "{http://www.w3.org/XML/1998/namespace}id"}
                ):
                    self.scope.matching_documents.add(source)
                local = attribute.rsplit("}", 1)[-1].lower()
                if local.startswith("on") or local in UNSUPPORTED_ATTRIBUTES:
                    self.issue(source, f"Unsupported XML attribute: {local}")
                if attribute in URI_ATTRIBUTES:
                    rel = node.get("rel", "").lower().split() if name == "link" else None
                    new = self.uri(source, attribute, value, origin=node, link_rel=rel)
                elif (namespace in {XHTML, SVG} and attribute in opf.ARIA_IDREF_ATTRIBUTES) or (
                    namespace == XHTML and attribute in XHTML_IDREF_ATTRIBUTES
                ):
                    new = self.idrefs(source, attribute, value, node)
                elif (
                    anchor
                    and attribute not in {"id", "{http://www.w3.org/XML/1998/namespace}id", "style"}
                    and anchor.expected_id in value.split()
                ):
                    self.issue(source, f"Unmapped anchor-dependent attribute: {local}")
                    continue
                elif attribute == "style" or (namespace == SVG and ("(" in value or "\\" in value)):
                    new = self.inline_css(source, value, node)
                else:
                    continue
                if new != value:
                    node.set(attribute, new)
                    changed = True
        return changed

    def checked(
        self, message: str = "Operation requires complete static reference coverage"
    ) -> ReferenceScan:
        self.run()
        self.require_complete(message, complete=self.anchor is None or self.anchor_found)
        return self

    def scan_xml(self, resource: str, media_type: str, parser: Any) -> None:
        tree = self.xml_trees.get(resource)
        if tree is None:
            tree = opf.parse_xml(
                read_xml(self.package.archive, resource),
                xhtml=media_type == "application/xhtml+xml",
                ncx=media_type == "application/x-dtbncx+xml",
                parser=parser,
            )
        if self.xml(resource, tree):
            if resource in self.xml_trees:
                self.changed_trees.add(resource)
            else:
                self.overlay[resource] = opf.xml_bytes(tree)

    def run(self) -> None:
        package = self.package
        resources = self.inventory if self.inventory is not None else package.resources()
        if self.xml(package.path, package.tree):
            package.dirty = True
        declared = set()
        text_bytes = 0
        parser = opf.xml_parser()
        for item in resources:
            if item.resource is None:
                self.issue(package.path, f"Unresolved manifest item: {item.id}")
                continue
            resource = item.resource
            if resource in declared:
                self.issue(resource, "Multiple manifest entries for one resource")
                continue
            declared.add(resource)
            if "scripted" in item.properties or "remote-resources" in item.properties:
                self.issue(resource, "Scripted or remote resource declaration")
            try:
                if item.media_type in XML_MEDIA or item.media_type == "text/css":
                    text_bytes += package.archive.getinfo(resource).file_size
                    if text_bytes > MAX_SCAN_BYTES:
                        raise EPUBError("RESOURCE_LIMIT", "Publication text exceeds scan limit")
                if item.media_type in XML_MEDIA:
                    self.scan_xml(resource, item.media_type, parser)
                elif item.media_type == "text/css":
                    self.stylesheet(resource, read_xml(package.archive, resource))
                elif item.media_type not in PASSIVE_MEDIA:
                    self.issue(resource, f"Unsupported media type: {item.media_type}")
            except (EPUBError, ValueError, RecursionError) as exc:
                self.issue(resource, str(exc))
        declared.update(("mimetype", "META-INF/container.xml", package.path))
        for info in package.archive.infolist():
            if not info.is_dir() and info.filename not in declared:
                self.issue(info.filename, "Unscanned archive member")


def check_references(package: Package, *, xml_trees: dict[str, Any] | None = None) -> None:
    ReferenceScan(package, xml_trees=xml_trees or {}).checked()


def incoming_references(package: Package, resource: str, xml_trees: dict[str, Any]) -> QueryResult:
    pages = ReferencePages([QueryRequest(source="", kind="references", resource=resource, limit=3)])
    ReferenceScan(package, pages={resource: pages}, xml_trees=xml_trees).checked()
    return pages.results([])[0]


def relocate_references(
    package: Package,
    trees: dict[str, Any],
    relocate: Relocator,
    ids: set[str],
    overlay: dict[str, bytes],
    *,
    inventory: list[models.ResourceInfo] | None = None,
) -> set[str]:
    scan = ReferenceScan(
        package, inventory=inventory, rewrite=relocate, xml_trees=trees, relocating_ids=ids
    ).checked()
    overlay.update(scan.overlay)
    return scan.changed_trees


def stylesheet_scan(package: Package, owner: str, *, tracked_ids: frozenset[str]) -> SelectorOwners:
    documents = package.document_paths()
    targets = package.resource_paths({"text/css"}) if owner in documents else set()
    if not targets:
        return {}
    scope = StylesheetScope(tracked_ids)
    scan = ReferenceScan(package, count_targets=targets, scope=scope)
    scan.run()
    return (
        scope.resolve(owner, documents, scan.counts) if scope.candidates and not scan.issues else {}
    )


def query_reference_pages(
    package: Package, requests: list[QueryRequest], inventory: list[models.ResourceInfo]
) -> Iterator[QueryResult]:
    groups: dict[str | None, list[QueryRequest]] = {}
    for request in requests:
        groups.setdefault(request.resource, []).append(request)
    css_paths = {
        item.resource
        for item in inventory
        if item.media_type == "text/css" and item.resource is not None
    }
    scoped = (
        {
            item.resource
            for item in inventory
            if item.media_type == "application/xhtml+xml" and item.resource
        }
        if css_paths
        else set()
    )
    documents = None
    results: dict[str | None, Iterator[QueryResult]] = {}
    for request in requests:
        target = request.resource
        if target and documents is None:
            documents = package.document_paths()
        if target not in results:
            resolve = target in scoped
            pages = {
                key: ReferencePages(batch)
                for key, batch in groups.items()
                if (key in scoped) == resolve
            }
            scan = ReferenceScan(
                package,
                inventory=inventory,
                pages=pages,
                scope=StylesheetScope() if resolve else None,
                count_targets=css_paths if resolve else None,
            )
            scan.run()
            for key, page in pages.items():
                issues = scan.issues
                if key and documents and scan.scope and scan.scope.candidates and not issues:
                    selectors = scan.scope.resolve(key, documents, scan.counts)
                    if selectors:
                        page = ReferencePages(groups[key])
                        selected = ReferenceScan(
                            package,
                            inventory=inventory,
                            pages={key: page},
                            external_selectors=selectors,
                        )
                        selected.run()
                        issues = selected.issues
                results[key] = iter(page.results(issues))
        yield next(results[target])


def query_references(package: Package, request: QueryRequest) -> QueryResult:
    return next(query_reference_pages(package, [request], package.resources()))


def rename(
    package: Package,
    op: models.ResourceRename | models.AnchorRename,
    overlay: dict[str, bytes],
    renames: dict[str, str],
) -> Change | None:
    source = op.resource
    if isinstance(op, models.AnchorRename):
        if package.version != "3.0" or source not in package.document_paths():
            raise EPUBError("UNSUPPORTED_TARGET", "Anchor rename requires declared EPUB 3 XHTML")
    else:
        check_name(op.destination)
        package.require_resource(
            source,
            "Only uniquely declared supported resources can be renamed",
            PASSIVE_MEDIA | XML_MEDIA | {"text/css"},
            code="UNSUPPORTED_TARGET",
        )
    require_target_digest(
        member_digest(package.archive, source),
        op.expected_sha256,
        "Resource digest differs from expectation",
    )
    if isinstance(op, models.AnchorRename):
        field, before, after = op.operation, op.expected_id, op.value
        selectors = stylesheet_scan(package, source, tracked_ids=frozenset((before, after)))
    else:
        selectors = {}
        field, before, after = "resource.path", source, op.destination
        if (
            not package.resource_path_allowed(after)
            or posixpath.splitext(before)[1].lower() != posixpath.splitext(after)[1].lower()
        ):
            raise EPUBError(
                "INVALID_TARGET",
                "Destination must preserve the resource extension and avoid reserved paths",
            )
        if before != after:
            package.require_available_resource_path(after, replacing=before)
    scan = ReferenceScan(package, rewrite=op, external_selectors=selectors).checked(
        "Cannot safely rename with unresolved reference coverage"
    )
    reject_if(scan.count != op.expected_references, "STALE_TARGET", "Reference count differs")
    if before == after:
        return None
    if isinstance(op, models.ResourceRename):
        renames[source] = after
    overlay.update(scan.overlay)
    return Change(
        field=field, resource=source, before=before, after=after, reference_count=scan.count
    )


def unused_images(package: Package) -> tuple[list[models.ResourceInfo], list[str]]:
    if package.protected:
        return [], ["Signed or encrypted publication"]
    cover = package.cover()
    candidates = {}
    items = package.manifest_items()
    referenced_ids = opf.package_id_references(package)
    for item in package.resources():
        if (
            item.resource is not None
            and item.media_type in opf.IMAGE_MEDIA
            and item.id not in referenced_ids
            and (cover is None or cover.resource != item.resource)
            and opf.ordinary_manifest_item(items[item.id])
        ):
            candidates[item.resource] = item
    scan = ReferenceScan(package, count_targets=set(candidates))
    scan.run()
    if scan.issues:
        return [], scan.issues
    return [item for path, item in candidates.items() if scan.counts[path] == 1], []
