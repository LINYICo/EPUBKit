import posixpath
import re
from collections.abc import Callable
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
from epubkit.models.base import name_set, reject_if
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


@dataclass(slots=True)
class StylesheetScope:
    tracked_ids: frozenset[str] = frozenset()
    links: dict[str, list[str]] = field(default_factory=dict)
    candidates: set[str] = field(default_factory=set)
    matching_documents: set[str] = field(default_factory=set)

    def resolve(
        self, owner: str, documents: set[str], counts: dict[str, int]
    ) -> tuple[dict[str, str], set[str]]:
        pending = {
            path: set(links)
            for path, links in self.links.items()
            if links and counts[path] == len(links) + 1
        }
        applicable = {owner}
        conflicts = self.matching_documents - {owner}
        dependents: dict[str, list[str]] = {}
        ready = list(documents)
        remaining = {}
        for target, sources in pending.items():
            remaining[target] = len(sources)
            for source in sources:
                dependents.setdefault(source, []).append(target)
        while ready:
            source = ready.pop()
            for target in dependents.get(source, []):
                remaining[target] -= 1
                if remaining[target] == 0:
                    if not applicable.isdisjoint(pending[target]):
                        applicable.add(target)
                    if not conflicts.isdisjoint(pending[target]):
                        conflicts.add(target)
                    ready.append(target)
        selectors = dict.fromkeys(self.candidates & applicable, owner)
        return selectors, conflicts.intersection(selectors)


class ReferencePages:
    def __init__(self, requests: list[QueryRequest]) -> None:
        if not requests or any(request.resource != requests[0].resource for request in requests):
            raise EPUBError("INVALID_QUERY", "Reference pages require one target")
        self.resource = requests[0].resource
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
        status: Literal["local", "external", "missing", "unsupported"],
    ) -> None:
        if self.resource is not None and target != self.resource:
            return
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
    rename: models.ResourceRename | None = None
    count_targets: InitVar[set[str] | None] = None
    anchor: models.AnchorRename | None = None
    external_selectors: dict[str, str] = field(default_factory=dict)
    conflicting_stylesheets: set[str] = field(default_factory=set)
    relocate: Relocator | None = None
    xml_trees: dict[str, Any] = field(default_factory=dict)
    virtual_resources: set[str] = field(default_factory=set)
    scope: StylesheetScope | None = None
    relocating_ids: InitVar[set[str] | None] = None
    pages: ReferencePages | None = None

    def __post_init__(
        self, count_targets: set[str] | None, relocating_ids: set[str] | None
    ) -> None:
        anchor = self.anchor
        self.anchor_ids = {anchor.expected_id, anchor.value} if anchor is not None else set()
        self.affected_ids = (relocating_ids or set()) | self.anchor_ids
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
        self, message: str, *, complete: bool = True, code: str = "INCOMPLETE_REFERENCES"
    ) -> None:
        if self.issues or not complete:
            raise EPUBError(code, message, {"issues": self.issues})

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
        status: Literal["local", "external", "missing", "unsupported"] = "unsupported"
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
            self.pages.add(source, attribute, href, target, fragment, status)
        if status != "local" or target is None or parsed is None:
            return href
        if self.anchor and target == self.anchor.resource and decoded_fragment is not None:
            if decoded_fragment.startswith("epubcfi("):
                self.issue(source, "CFI fragment requires explicit anchor analysis")
            if decoded_fragment == self.anchor.expected_id:
                self.count += 1
                return href.rsplit("#", 1)[0] + "#" + quote(self.anchor.value, safe="-._~")
        if (
            attribute == "css.url"
            and target == source
            and source in self.stylesheet_resources
            and decoded_fragment in self.affected_ids
        ):
            self.issue(source, "External CSS fragment has uncertain document scope")
        if self.relocate is not None:
            if (
                source == self.package.path
                and attribute == "href"
                and origin is not None
                and origin.tag == "{http://www.idpf.org/2007/opf}item"
            ):
                return href
            return self.relocate(source, attribute, href, target, fragment, origin)
        if self.rename is not None:
            moving_target = target == self.rename.resource
            moving_source = source == self.rename.resource
            self.count += moving_target
            if moving_target or moving_source:
                new_source = self.rename.destination if moving_source else source
                new_target = self.rename.destination if moving_target else target
                if parsed.path or new_source != new_target:
                    return paths.relative_href(new_source, new_target) + href[len(parsed.path) :]
        return href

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

    def css_tokens(
        self,
        source: str,
        tokens: list[Any],
        depth: int = 0,
        *,
        local_selector: bool = False,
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
            if kind == "hash":
                if local_selector and token.is_identifier:
                    if self.scope is not None and source in self.counts:
                        self.scope.candidates.add(source)
                        continue
                    href = "#" + quote(token.value, safe="-._~")
                    owner = self.external_selectors.get(source, source)
                    if token.value in self.anchor_ids and source in self.conflicting_stylesheets:
                        self.issue(source, "Shared CSS selector has another document ID")
                    new = self.uri(source, "css.id-selector", href, selector_owner=owner)
                    if (
                        self.anchor is not None
                        and owner == self.anchor.resource
                        and self.anchor.expected_id != self.anchor.value
                        and token.value == self.anchor.value
                    ):
                        self.issue(source, "CSS selector already uses destination ID")
                    if new != href:
                        identifier = css_serializer.serialize_identifier(
                            unquote(new[1:], errors="strict")
                        )
                        tokens[index] = css.parse_one_component_value("#" + identifier)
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
                    selector = css.serialize(token.content)[:160]
                    self.issue(
                        source, f"CSS attribute selector may depend on resource URI: {selector}"
                    )
                changed |= self.css_tokens(
                    source,
                    token.arguments if function is not None else token.content,
                    depth + 1,
                    local_selector=local_selector and function in {"is", "not", "where", "has"},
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
                    local_selector=local_selectors and rule.type == "qualified-rule",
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
        if self.anchor is not None and source == self.anchor.resource:
            old = self.anchor.expected_id
            new = self.anchor.value
            matches = tree.xpath("//*[@id=$value or @xml:id=$value]", value=old)
            collisions = tree.xpath("//*[@id=$value or @xml:id=$value]", value=new)
            if (
                len(matches) != 1
                or matches[0].get("id") != old
                or matches[0].get("{http://www.w3.org/XML/1998/namespace}id") is not None
            ):
                raise EPUBError("STALE_TARGET", "Expected one plain XHTML ID")
            if old != new and collisions:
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
                    self.anchor is not None
                    and source == self.anchor.resource
                    and attribute not in {"id", "{http://www.w3.org/XML/1998/namespace}id", "style"}
                    and self.anchor.expected_id in value.split()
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
        self.require_complete(message)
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
        resources = package.resources()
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
        scanned = declared | {"mimetype", "META-INF/container.xml", package.path}
        for info in package.archive.infolist():
            if not info.is_dir() and info.filename not in scanned:
                self.issue(info.filename, "Unscanned archive member")


def check_references(package: Package, *, xml_trees: dict[str, Any] | None = None) -> None:
    ReferenceScan(package, xml_trees=xml_trees or {}).checked()


def incoming_references(package: Package, resource: str, xml_trees: dict[str, Any]) -> QueryResult:
    pages = ReferencePages([QueryRequest(source="", kind="references", resource=resource, limit=3)])
    ReferenceScan(package, pages=pages, xml_trees=xml_trees).checked()
    return pages.results([])[0]


def relocate_references(
    package: Package,
    trees: dict[str, Any],
    relocate: Relocator,
    ids: set[str],
    overlay: dict[str, bytes],
) -> set[str]:
    scan = ReferenceScan(package, relocate=relocate, xml_trees=trees, relocating_ids=ids).checked()
    overlay.update(scan.overlay)
    return scan.changed_trees


def query_reference_pages(package: Package, requests: list[QueryRequest]) -> list[QueryResult]:
    pages = ReferencePages(requests)
    owner = pages.resource
    targets = (
        package.resource_paths({"text/css"})
        if owner and owner in package.document_paths()
        else set()
    )
    scope = StylesheetScope() if targets else None
    scan = ReferenceScan(package, count_targets=targets, pages=pages, scope=scope)
    scan.run()
    if owner and scope and scope.candidates and not scan.issues:
        selectors, _ = scope.resolve(owner, package.document_paths(), scan.counts)
        if selectors:
            pages = ReferencePages(requests)
            scan = ReferenceScan(package, external_selectors=selectors, pages=pages)
            scan.run()
    return pages.results(scan.issues)


def query_references(package: Package, request: QueryRequest) -> QueryResult:
    return query_reference_pages(package, [request])[0]


def rename_resource(
    package: Package, op: models.ResourceRename, overlay: dict[str, bytes], renames: dict[str, str]
) -> Change | None:
    source, destination = op.resource, op.destination
    check_name(destination)
    package.require_resource(
        source,
        "Only uniquely declared supported resources can be renamed",
        PASSIVE_MEDIA | XML_MEDIA | {"text/css"},
        code="UNSUPPORTED_TARGET",
    )
    if member_digest(package.archive, source) != op.expected_sha256:
        raise EPUBError("STALE_TARGET", "Resource digest differs from expectation")
    if (
        not package.resource_path_allowed(destination)
        or posixpath.splitext(source)[1].lower() != posixpath.splitext(destination)[1].lower()
    ):
        raise EPUBError(
            "INVALID_TARGET",
            "Destination must preserve the resource extension and avoid reserved paths",
        )
    if destination != source:
        package.require_available_resource_path(destination, replacing=source)
    scan = ReferenceScan(package, op).checked(
        "Cannot safely rename with unresolved reference coverage"
    )
    change = rename_change(scan, overlay, op, "resource.path", source, destination)
    if change:
        renames[source] = destination
    return change


def rename_change(
    scan: ReferenceScan,
    overlay: dict[str, bytes],
    op: models.ResourceRename | models.AnchorRename,
    field: str,
    before: str,
    after: str,
) -> Change | None:
    reject_if(scan.count != op.expected_references, "STALE_TARGET", "Reference count differs")
    if before == after:
        return None
    overlay.update(scan.overlay)
    return Change(
        field=field, resource=op.resource, before=before, after=after, reference_count=scan.count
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


def rename_anchor(
    package: Package, op: models.AnchorRename, overlay: dict[str, bytes]
) -> Change | None:
    if package.version != "3.0" or op.resource not in package.document_paths():
        raise EPUBError("UNSUPPORTED_TARGET", "Anchor rename requires declared EPUB 3 XHTML")
    if member_digest(package.archive, op.resource) != op.expected_sha256:
        raise EPUBError("STALE_TARGET", "Anchor resource digest differs")
    targets = package.resource_paths({"text/css"})
    selectors, conflicts = {}, set()
    if targets:
        scope = StylesheetScope(frozenset((op.expected_id, op.value)))
        inventory = ReferenceScan(package, count_targets=targets, scope=scope)
        inventory.run()
        if not inventory.issues:
            selectors, conflicts = scope.resolve(
                op.resource, package.document_paths(), inventory.counts
            )
    scan = ReferenceScan(
        package, anchor=op, external_selectors=selectors, conflicting_stylesheets=conflicts
    )
    scan.run()
    scan.require_complete(
        "Cannot safely rename anchor with unresolved reference coverage", complete=scan.anchor_found
    )
    return rename_change(scan, overlay, op, "content.anchor_rename", op.expected_id, op.value)
