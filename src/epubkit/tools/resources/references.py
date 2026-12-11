import posixpath
import re
from collections.abc import Callable
from importlib import import_module
from typing import Any, Literal
from urllib.parse import quote, unquote, urlsplit

from epubkit.book.archive import check_name, has_member, member_digest, read_xml
from epubkit.book.package import FONT_MEDIA, Package, parse_xml, xml_bytes, xml_parser
from epubkit.book.paths import (
    decode_fragment,
    is_http_link,
    relative_href,
    resolve_resource,
)
from epubkit.models import (
    AnchorRename,
    Change,
    EPUBError,
    QueryRequest,
    QueryResult,
    ReferenceInfo,
    ResourceInfo,
    ResourceRemove,
    ResourceRename,
)
from epubkit.tools.css.syntax import (
    css,
    parse_declarations,
    parse_rules,
    stylesheet_bytes,
)

css_serializer: Any = import_module("tinycss2.serializer")
XML_BASE = "{http://www.w3.org/XML/1998/namespace}base"
XHTML = "http://www.w3.org/1999/xhtml"
SVG = "http://www.w3.org/2000/svg"
XLINK = "{http://www.w3.org/1999/xlink}href"
XML_MEDIA = {"application/xhtml+xml", "image/svg+xml", "application/x-dtbncx+xml"}
IMAGE_MEDIA = {"image/jpeg", "image/png", "image/gif", "image/webp"}
PASSIVE_MEDIA = IMAGE_MEDIA | FONT_MEDIA
URI_ATTRIBUTES = {
    "href",
    "src",
    "data",
    "poster",
    "longdesc",
    "cite",
    "background",
    "action",
    "formaction",
    "profile",
    "usemap",
    "manifest",
    "icon",
    "classid",
    "codebase",
    "archive",
    "code",
    "lowsrc",
    "dynsrc",
    "altimg",
    "definitionURL",
    XLINK,
}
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
ARIA_IDREF_ATTRIBUTES = {
    "aria-activedescendant",
    "aria-controls",
    "aria-describedby",
    "aria-details",
    "aria-errormessage",
    "aria-flowto",
    "aria-labelledby",
    "aria-owns",
}
XHTML_IDREF_ATTRIBUTES = {"for", "form", "headers", "itemref", "list"}


SAFE_SELECTOR_ATTRIBUTES = {
    "class",
    "lang",
    "dir",
    "role",
    "type",
    "rel",
    "media",
    "title",
    "alt",
    "aria-label",
    "aria-hidden",
    "aria-level",
    "aria-expanded",
    "aria-current",
    "aria-description",
    "aria-roledescription",
}


def independent_attribute_selector(
    tokens: list[Any], namespaces: dict[str, str] | None = None
) -> bool:
    parts = [token for token in tokens if token.type not in {"whitespace", "comment"}]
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
        return (
            attribute in SAFE_SELECTOR_ATTRIBUTES
            or attribute in URI_ATTRIBUTES
            or attribute in XHTML_IDREF_ATTRIBUTES
            or attribute in ARIA_IDREF_ATTRIBUTES
            or attribute in {"id", "epub:type"}
        )
    if attribute not in SAFE_SELECTOR_ATTRIBUTES | {"epub:type"}:
        return False
    if (
        len(parts) not in {3, 4}
        or parts[1].type != "literal"
        or parts[1].value not in {"=", "~=", "|=", "^=", "$=", "*="}
        or parts[2].type not in {"ident", "string"}
    ):
        return False
    return len(parts) == 3 or (
        parts[3].type == "ident" and parts[3].value.lower() in {"i", "s"}
    )


class ReferenceScan:
    def __init__(
        self,
        package: Package,
        rename: ResourceRename | None = None,
        request: QueryRequest | None = None,
        collect_text: Callable[[str], None] | None = None,
        reject_external: bool = False,
        count_targets: set[str] | None = None,
        anchor: AnchorRename | None = None,
        external_selectors: dict[str, str] | None = None,
        shared_ids: dict[str, set[str]] | None = None,
        relocate: Callable[[str, str, str, str, str | None, Any], str] | None = None,
        xml_trees: dict[str, Any] | None = None,
        virtual_resources: set[str] | None = None,
        collect_document_ids: bool = False,
        relocating_ids: set[str] | None = None,
        page_requests: list[QueryRequest] | None = None,
    ):
        self.package = package
        self.rename = rename
        self.anchor = anchor
        self.affected_ids = (relocating_ids or set()) | (
            {anchor.expected_id, anchor.value} if anchor is not None else set()
        )
        self.stylesheet_resources: set[str] = set()
        self.external_selectors = external_selectors or {}
        self.shared_ids = shared_ids or {}
        self.relocate = relocate
        self.xml_trees = xml_trees or {}
        self.virtual_resources = virtual_resources or set()
        self.stylesheet_links: dict[str, list[str]] = {}
        self.document_ids: dict[str, set[str]] = {}
        self.collect_document_ids = collect_document_ids
        self.anchor_found = False
        self.request = request
        self.collect_text = collect_text
        self.reject_external = reject_external
        self.counts = dict.fromkeys(count_targets or (), 0)
        self.scanned_count = 0
        self.matched_count = 0
        self.page_requests = (
            page_requests if page_requests is not None else [request] if request else []
        )
        self.reference_pages: list[list[ReferenceInfo]] = [
            [] for _ in self.page_requests
        ]
        self.references = self.reference_pages[0] if self.reference_pages else []
        self.issues: list[str] = []
        self.overlay: dict[str, bytes] = {}
        self.count = 0

    def issue(self, source: str, reason: str) -> None:
        message = f"{source}: {reason}"
        if message not in self.issues and len(self.issues) < MAX_ISSUES:
            self.issues.append(message)

    def uri(
        self,
        source: str,
        attribute: str,
        href: str,
        *,
        selector_owner: str | None = None,
        stylesheet_link: bool = False,
        manifest_href: bool = False,
        origin: Any = None,
    ) -> str:
        target = None
        fragment = None
        decoded_fragment = None
        status: Literal["local", "external", "missing", "unsupported"] = "unsupported"
        try:
            if any(ord(char) <= 32 or ord(char) == 127 for char in href):
                raise ValueError("Whitespace or control character")
            parsed = urlsplit(href)
            fragment = parsed.fragment or None
            if parsed.scheme or parsed.netloc:
                status = "external"
                static_hyperlink = (
                    origin is not None
                    and origin.tag == f"{{{XHTML}}}a"
                    and attribute == "href"
                    and (
                        is_http_link(parsed)
                        or (
                            parsed.scheme in {"mailto", "tel"}
                            and bool(parsed.path)
                            and not parsed.netloc
                        )
                    )
                )
                metadata_link = (
                    source == self.package.path
                    and origin is not None
                    and origin.tag == "{http://www.idpf.org/2007/opf}link"
                    and origin.getparent() is self.package.metadata
                    and attribute == "href"
                    and is_http_link(parsed)
                )
                if self.reject_external and not (static_hyperlink or metadata_link):
                    self.issue(source, "External or embedded URI is unsupported")
                if attribute == "css.import":
                    self.issue(source, "External CSS import")
                if parsed.scheme.lower() == "data" and not href.lower().startswith(
                    (
                        "data:image/png;",
                        "data:image/jpeg;",
                        "data:image/gif;",
                        "data:image/webp;",
                    )
                ):
                    self.issue(source, "Unscanned embedded data URI")
                if parsed.scheme.lower() not in {
                    "http",
                    "https",
                    "mailto",
                    "tel",
                    "data",
                    "",
                }:
                    self.issue(source, "Unsupported external URI scheme")
            else:
                if parsed.query:
                    raise ValueError("Unsupported local URI query")
                if fragment is not None:
                    decoded_fragment = decode_fragment(fragment)
                target = (
                    resolve_resource(source, parsed.path)
                    if parsed.path
                    else selector_owner or source
                )
                status = (
                    "local"
                    if (
                        target in self.virtual_resources
                        or (
                            has_member(self.package.archive, target)
                            and not self.package.archive.getinfo(target).is_dir()
                        )
                    )
                    else "missing"
                )
                if status == "missing":
                    self.issue(source, f"Missing local resource: {target}")
        except EPUBError, ValueError:
            self.issue(source, f"Unsupported URI in {attribute}")
        if target is not None and target in self.counts and status == "local":
            self.counts[target] += 1
            if (stylesheet_link or attribute == "css.import") and fragment is None:
                self.stylesheet_links.setdefault(target, []).append(source)
        self.scanned_count += 1
        if self.scanned_count > MAX_REFERENCES:
            raise EPUBError("RESOURCE_LIMIT", "Reference count exceeds limit")
        request = self.request
        if request is not None and (
            request.resource is None or target == request.resource
        ):
            for page, rows in zip(
                self.page_requests, self.reference_pages, strict=True
            ):
                if (
                    not page.count_only
                    and page.offset <= self.matched_count < page.offset + page.limit
                ):
                    rows.append(
                        ReferenceInfo(
                            source=source,
                            attribute=attribute,
                            href=href,
                            target=target,
                            fragment=fragment,
                            status=status,
                        )
                    )
            self.matched_count += 1
        if (
            self.anchor is not None
            and target == self.anchor.resource
            and status == "local"
            and fragment is not None
        ):
            if decoded_fragment is not None and decoded_fragment.startswith("epubcfi("):
                self.issue(source, "CFI fragment requires explicit anchor analysis")
            if decoded_fragment == self.anchor.expected_id:
                self.count += 1
                return (
                    href.rsplit("#", 1)[0] + "#" + quote(self.anchor.value, safe="-._~")
                )
        if (
            attribute == "css.url"
            and target == source
            and source in self.stylesheet_resources
            and decoded_fragment in self.affected_ids
        ):
            self.issue(source, "External CSS fragment has uncertain document scope")
        if self.relocate is not None and status == "local" and target is not None:
            if manifest_href:
                return href
            return self.relocate(source, attribute, href, target, fragment, origin)
        if self.rename is not None and status == "local" and target is not None:
            moving_target = target == self.rename.resource
            moving_source = source == self.rename.resource
            if moving_target:
                self.count += 1
            if moving_target or moving_source:
                new_source = self.rename.destination if moving_source else source
                new_target = self.rename.destination if moving_target else target
                parsed = urlsplit(href)
                if not parsed.path and new_source == new_target:
                    return href
                return relative_href(new_source, new_target) + href[len(parsed.path) :]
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
        color_value: bool = False,
        namespaces: dict[str, str] | None = None,
        origin: Any = None,
    ) -> bool:
        if depth > 64:
            self.issue(source, "CSS nesting exceeds scan limit")
            return False
        changed = False
        import_pending = False
        for index, token in enumerate(tokens):
            kind = token.type
            if kind == "hash":
                if local_selector and token.is_identifier:
                    href = "#" + quote(token.value, safe="-._~")
                    owner = self.external_selectors.get(source, source)
                    if (
                        self.anchor is not None
                        and token.value in {self.anchor.expected_id, self.anchor.value}
                        and self.shared_ids.get(source, set())
                        & {self.anchor.expected_id, self.anchor.value}
                    ):
                        self.issue(
                            source, "Shared CSS selector has another document ID"
                        )
                    new = self.uri(
                        source, "css.id-selector", href, selector_owner=owner
                    )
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
                elif self.anchor is not None and token.value in {
                    self.anchor.expected_id,
                    self.anchor.value,
                }:
                    self.issue(source, "CSS hash may depend on renamed anchor")
            if self.collect_text is not None:
                value = getattr(token, "value", None)
                if isinstance(value, str):
                    self.collect_text(value)
            if kind in {"whitespace", "comment"}:
                continue
            if kind == "error":
                self.issue(source, "CSS parse error")
            if kind == "at-keyword":
                import_pending = token.lower_value == "import"
                if token.lower_value == "namespace":
                    self.issue(source, "Nested CSS namespace rule")
                continue
            if kind == "url" or (kind == "string" and import_pending):
                old = token.value
                new = self.uri(
                    source,
                    "css.import" if import_pending else "css.url",
                    old,
                    origin=origin,
                )
                if new != old:
                    quoted = '"' + css_serializer.serialize_string_value(new) + '"'
                    syntax = quoted if kind == "string" else "url(" + quoted + ")"
                    tokens[index] = css.parse_one_component_value(syntax)
                    changed = True
            elif kind == "function":
                if token.lower_name == "url":
                    args = [
                        arg
                        for arg in token.arguments
                        if arg.type not in {"whitespace", "comment"}
                    ]
                    if len(args) != 1 or args[0].type != "string":
                        self.issue(source, "Unsupported CSS url() form")
                    else:
                        old = args[0].value
                        new = self.uri(
                            source,
                            "css.import" if import_pending else "css.url",
                            old,
                            origin=origin,
                        )
                        if new != old:
                            quoted = (
                                '"' + css_serializer.serialize_string_value(new) + '"'
                            )
                            tokens[index] = css.parse_one_component_value(
                                "url(" + quoted + ")"
                            )
                            changed = True
                else:
                    if token.lower_name in {
                        "image-set",
                        "-webkit-image-set",
                        "image",
                        "src",
                        "attr",
                        "var",
                    } and not (color_value and token.lower_name == "var"):
                        self.issue(
                            source,
                            f"Unsupported dynamic or string CSS reference: {token.lower_name}",
                        )
                    changed = (
                        self.css_tokens(
                            source,
                            token.arguments,
                            depth + 1,
                            local_selector=local_selector
                            and token.lower_name in {"is", "not", "where", "has"},
                            color_value=color_value,
                            namespaces=namespaces,
                            origin=origin,
                        )
                        or changed
                    )
            elif kind in {"[] block", "{} block", "() block"}:
                if kind == "[] block" and not independent_attribute_selector(
                    token.content, namespaces
                ):
                    self.issue(
                        source,
                        "CSS attribute selector may depend on resource URI: "
                        + css.serialize(token.content)[:160],
                    )
                changed = (
                    self.css_tokens(
                        source,
                        token.content,
                        depth + 1,
                        namespaces=namespaces,
                        origin=origin,
                    )
                    or changed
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
        declarations = parse_declarations(tokens)
        if any(
            item.type not in {"declaration", "whitespace", "comment"}
            for item in declarations
        ):
            return self.css_tokens(source, tokens, namespaces=namespaces, origin=origin)
        changed = False
        start = 0
        for end in range(len(tokens) + 1):
            if end < len(tokens) and not (
                tokens[end].type == "literal" and tokens[end].value == ";"
            ):
                continue
            segment = tokens[start:end]
            significant = [
                token
                for token in segment
                if token.type not in {"whitespace", "comment"}
            ]
            color = (
                len(significant) >= 2
                and significant[0].type == "ident"
                and significant[0].lower_value in {"color", "background-color"}
                and significant[1].type == "literal"
                and significant[1].value == ":"
            )
            if self.css_tokens(
                source,
                segment,
                color_value=color,
                namespaces=namespaces,
                origin=origin,
            ):
                tokens[start:end] = segment
                changed = True
            start = end + 1
        return changed

    def stylesheet_rules(
        self,
        source: str,
        rules: list[Any],
        *,
        local_selectors: bool = False,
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
                if rule.type == "at-rule" and rule.lower_at_keyword == "namespace":
                    parts = [
                        token
                        for token in rule.prelude
                        if token.type not in {"whitespace", "comment"}
                    ]
                    if len(parts) == 2 and parts[0].type == "ident":
                        uri = parts[1]
                        if uri.type in {"url", "string"}:
                            namespaces[parts[0].value] = uri.value
                        elif uri.type == "function" and uri.lower_name == "url":
                            args = [
                                token
                                for token in uri.arguments
                                if token.type not in {"whitespace", "comment"}
                            ]
                            if len(args) == 1 and args[0].type == "string":
                                namespaces[parts[0].value] = args[0].value
                    continue
                if rule.type == "at-rule" and rule.lower_at_keyword == "import":
                    lead = css.parse_one_component_value("@import")
                    tokens = [lead, *rule.prelude]
                    dirty = self.css_tokens(source, tokens, namespaces=namespaces)
                    if dirty:
                        rule.prelude = tokens[1:]
                    changed = dirty or changed
                else:
                    changed = (
                        self.css_tokens(
                            source,
                            rule.prelude,
                            local_selector=local_selectors
                            and rule.type == "qualified-rule",
                            namespaces=namespaces,
                        )
                        or changed
                    )
                if rule.content is not None:
                    if rule.type == "at-rule" and rule.lower_at_keyword in {
                        "media",
                        "supports",
                        "layer",
                        "container",
                        "starting-style",
                    }:
                        nested = parse_rules(rule.content)
                        if self.stylesheet_rules(
                            source,
                            nested,
                            local_selectors=local_selectors,
                            namespaces=namespaces,
                            depth=depth + 1,
                        ):
                            rule.content = css.parse_component_value_list(
                                css.serialize(nested)
                            )
                            changed = True
                    else:
                        changed = (
                            self.declaration_tokens(
                                source, rule.content, namespaces=namespaces
                            )
                            or changed
                        )
        return changed

    def stylesheet(self, source: str, data: bytes) -> None:
        if self.affected_ids:
            self.stylesheet_resources.add(source)
        rules, encoding = css.parse_stylesheet_bytes(data)
        if self.stylesheet_rules(
            source, rules, local_selectors=source in self.external_selectors
        ):
            if encoding.name != "utf-8":
                self.issue(source, "Only UTF-8 stylesheets can be rewritten")
                return
            self.overlay[source] = stylesheet_bytes(
                rules, bom=data.startswith(b"\xef\xbb\xbf")
            )

    def embedded_stylesheet(self, source: str, value: str) -> str:
        rules = css.parse_stylesheet(value)
        if self.stylesheet_rules(source, rules, local_selectors=True):
            return css.serialize(rules)
        return value

    def inline_css(self, source: str, value: str, origin: Any = None) -> str:
        tokens = css.parse_component_value_list(value)
        if self.declaration_tokens(source, tokens, origin=origin):
            return css.serialize(tokens)
        return value

    def xml(self, source: str, tree: Any) -> bool:
        if tree.xpath("//processing-instruction()"):
            self.issue(source, "XML processing instructions are not analyzed")
        if any(
            node.get(XML_BASE) is not None
            for node in tree.iter()
            if isinstance(node.tag, str)
        ):
            self.issue(source, "xml:base is not supported")
            return False
        if any(node.tag == f"{{{XHTML}}}base" for node in tree.iter()):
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
                or matches[0].get("{http://www.w3.org/XML/1998/namespace}id")
                is not None
            ):
                raise EPUBError("STALE_TARGET", "Expected one plain XHTML ID")
            if old != new and collisions:
                raise EPUBError("DUPLICATE_ID", "Anchor destination already exists")
            if not matches[0].tag.startswith(f"{{{XHTML}}}"):
                raise EPUBError("UNSUPPORTED_TARGET", "Anchor must be an XHTML element")
            matches[0].set("id", new)
            self.anchor_found = True
            changed = old != new
        for node in tree.iter():
            if self.collect_text is not None:
                if node.tail:
                    self.collect_text(node.tail)
                if isinstance(node.tag, str) and node.text:
                    self.collect_text(node.text)
            if not isinstance(node.tag, str):
                continue
            namespace, _, name = node.tag.lstrip("{").partition("}")
            if namespace not in KNOWN_NAMESPACES:
                self.issue(source, "Unknown XML namespace")
            if name in {
                "script",
                "iframe",
                "embed",
                "object",
                "foreignObject",
                "animate",
                "set",
                "animateMotion",
                "animateTransform",
            }:
                self.issue(source, f"Unsupported dynamic XML element: {name}")
            if name == "style" and namespace in {XHTML, SVG}:
                if len(node):
                    self.issue(source, "Mixed style element")
                elif node.text:
                    new = self.embedded_stylesheet(source, node.text)
                    if new != node.text:
                        node.text = new
                        changed = True
            for attribute, value in list(node.attrib.items()):
                if self.collect_text is not None:
                    self.collect_text(value)
                local = attribute.rsplit("}", 1)[-1].lower()
                if local.startswith("on") or local in {
                    "srcset",
                    "imagesrcset",
                    "ping",
                    "srcdoc",
                    "http-equiv",
                }:
                    self.issue(source, f"Unsupported XML attribute: {local}")
                if attribute in URI_ATTRIBUTES:
                    if (
                        name == "link"
                        and "stylesheet" in node.get("rel", "").lower().split()
                    ):
                        try:
                            parsed = urlsplit(value)
                        except ValueError:
                            self.issue(source, "Malformed stylesheet URI")
                        else:
                            if parsed.scheme or parsed.netloc:
                                self.issue(source, "External stylesheet")
                    new = self.uri(
                        source,
                        attribute,
                        value,
                        origin=node,
                        manifest_href=(
                            source == self.package.path
                            and namespace == "http://www.idpf.org/2007/opf"
                            and name == "item"
                            and attribute == "href"
                        ),
                        stylesheet_link=(
                            namespace == XHTML
                            and name == "link"
                            and attribute == "href"
                            and node.get("rel", "").lower().split() == ["stylesheet"]
                        ),
                    )
                elif (
                    namespace in {XHTML, SVG} and attribute in ARIA_IDREF_ATTRIBUTES
                ) or (namespace == XHTML and attribute in XHTML_IDREF_ATTRIBUTES):
                    new = self.idrefs(source, attribute, value, node)
                elif (
                    self.anchor is not None
                    and source == self.anchor.resource
                    and attribute
                    not in {"id", "{http://www.w3.org/XML/1998/namespace}id", "style"}
                    and self.anchor.expected_id in value.split()
                ):
                    self.issue(source, f"Unmapped anchor-dependent attribute: {local}")
                    continue
                elif attribute == "style" or (
                    namespace == SVG and ("(" in value or "\\" in value)
                ):
                    new = self.inline_css(source, value, node)
                else:
                    continue
                if new != value:
                    node.set(attribute, new)
                    changed = True
        return changed

    def run(self) -> None:
        package = self.package
        resources = package.resources()
        if self.xml(package.path, package.tree):
            package.dirty = True
        declared = set()
        text_bytes = 0
        parser = xml_parser()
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
                if item.media_type in XML_MEDIA | {"text/css"}:
                    text_bytes += package.archive.getinfo(resource).file_size
                    if text_bytes > MAX_SCAN_BYTES:
                        raise EPUBError(
                            "RESOURCE_LIMIT", "Publication text exceeds scan limit"
                        )
                if item.media_type in XML_MEDIA:
                    tree = self.xml_trees.get(resource)
                    if tree is None:
                        tree = parse_xml(
                            read_xml(package.archive, resource),
                            xhtml=item.media_type == "application/xhtml+xml",
                            ncx=item.media_type == "application/x-dtbncx+xml",
                            parser=parser,
                        )
                    if (
                        self.collect_document_ids
                        and item.media_type == "application/xhtml+xml"
                    ):
                        self.document_ids[resource] = set(
                            tree.xpath("//@id | //@xml:id")
                        )
                    if self.xml(resource, tree):
                        self.overlay[resource] = xml_bytes(tree)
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


def check_references(
    package: Package,
    resource: str | None = None,
    *,
    count_targets: set[str] | None = None,
    relocate: Callable[[str, str, str, str, str | None, Any], str] | None = None,
    xml_trees: dict[str, Any] | None = None,
    relocating_ids: set[str] | None = None,
) -> ReferenceScan:
    request = (
        QueryRequest(source="", kind="references", resource=resource, limit=3)
        if resource is not None
        else None
    )
    scan = ReferenceScan(
        package,
        request=request,
        reject_external=True,
        count_targets=count_targets,
        relocate=relocate,
        xml_trees=xml_trees,
        relocating_ids=relocating_ids,
    )
    scan.run()
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Operation requires complete static reference coverage",
            {"issues": scan.issues},
        )
    return scan


def stylesheet_scope(
    package: Package, owner: str | None
) -> tuple[dict[str, str], dict[str, set[str]]]:
    if owner is None or owner not in {
        document.resource for document in package.documents()
    }:
        return {}, {}
    targets = {
        item.resource
        for item in package.resources()
        if item.resource is not None and item.media_type == "text/css"
    }
    if not targets:
        return {}, {}
    inventory = ReferenceScan(package, count_targets=targets, collect_document_ids=True)
    inventory.run()
    if inventory.issues:
        return {}, {}
    pending = {
        target: set(links)
        for target, links in inventory.stylesheet_links.items()
        if links and inventory.counts[target] == len(links) + 1
    }
    scopes: dict[str, set[str]] = {
        document: {document} for document in inventory.document_ids
    }
    dependents: dict[str, list[str]] = {}
    ready = []
    remaining = {}
    for target, sources in pending.items():
        remaining[target] = len(sources)
        for source in sources:
            dependents.setdefault(source, []).append(target)
    ready.extend(scopes)
    while ready:
        source = ready.pop()
        for target in dependents.get(source, []):
            remaining[target] -= 1
            if remaining[target] == 0:
                scopes[target] = set().union(
                    *(scopes[parent] for parent in pending[target])
                )
                ready.append(target)
    mapped = {target: owner for target in targets if owner in scopes.get(target, set())}
    shared_ids = {
        target: set().union(
            *(inventory.document_ids[doc] for doc in scopes[target] - {owner})
        )
        for target in mapped
        if scopes[target] != {owner}
    }
    return mapped, shared_ids


def query_reference_pages(
    package: Package, requests: list[QueryRequest]
) -> list[QueryResult]:
    if not requests or any(
        request.resource != requests[0].resource for request in requests
    ):
        raise EPUBError("INVALID_QUERY", "Reference pages require one target")
    selectors, _ = stylesheet_scope(package, requests[0].resource)
    scan = ReferenceScan(
        package,
        request=requests[0],
        reject_external=True,
        external_selectors=selectors,
        page_requests=requests,
    )
    scan.run()
    return [
        QueryResult(
            references=rows,
            issues=scan.issues,
            next_offset=(
                request.offset + request.limit
                if not request.count_only
                and request.offset + request.limit < scan.matched_count
                else None
            ),
            total=scan.matched_count,
            coverage_complete=not scan.issues,
        )
        for request, rows in zip(requests, scan.reference_pages, strict=True)
    ]


def query_references(package: Package, request: QueryRequest) -> QueryResult:
    return query_reference_pages(package, [request])[0]


def rename_resource(
    package: Package,
    operation: ResourceRename,
    overlay: dict[str, bytes],
    renames: dict[str, str],
) -> Change | None:
    source, destination = operation.resource, operation.destination
    check_name(destination)
    matches = [item for item in package.resources() if item.resource == source]
    if len(matches) != 1 or matches[0].media_type not in PASSIVE_MEDIA | XML_MEDIA | {
        "text/css"
    }:
        raise EPUBError(
            "UNSUPPORTED_TARGET",
            "Only uniquely declared supported resources can be renamed",
        )
    if member_digest(package.archive, source) != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Resource digest differs from expectation")
    if (
        destination.endswith("/")
        or destination == "mimetype"
        or destination.startswith("META-INF/")
        or destination == package.path
        or any(ord(char) < 32 or ord(char) == 127 for char in destination)
        or posixpath.splitext(source)[1].lower()
        != posixpath.splitext(destination)[1].lower()
    ):
        raise EPUBError(
            "INVALID_TARGET",
            "Destination must preserve the resource extension and avoid reserved paths",
        )
    if destination != source:
        package.require_available_resource_path(destination, replacing=source)
    scan = ReferenceScan(package, operation, reject_external=True)
    scan.run()
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Cannot safely rename with unresolved reference coverage",
            {
                "issues": scan.issues,
            },
        )
    if scan.count != operation.expected_references:
        raise EPUBError("STALE_TARGET", "Reference count differs from expectation")
    if source == destination:
        return None
    overlay.update(scan.overlay)
    renames[source] = destination
    return Change(
        field="resource.path",
        before=source,
        after=destination,
        resource=source,
        reference_count=scan.count,
    )


def ordinary_manifest_item(node: Any) -> bool:
    return set(node.attrib) == {"id", "href", "media-type"} and not len(node)


def package_id_references(
    package: Package, *, excluding: Any = None, include_ids: bool = False
) -> set[str]:
    return {
        token
        for node in package.tree.iter()
        if node is not excluding and isinstance(node.tag, str)
        for key, value in node.attrib.items()
        if include_ids or key not in {"id", "{http://www.w3.org/XML/1998/namespace}id"}
        for token in value.replace("#", " ").split()
    }


def remove_manifest_asset(
    package: Package, resource: str, node: Any, deletions: set[str]
) -> None:
    node.getparent().remove(node)
    package.dirty = True
    deletions.add(resource)


def unused_images(package: Package) -> tuple[list[ResourceInfo], list[str]]:
    if package.protected:
        return [], ["Signed or encrypted publication"]
    cover = package.cover()
    candidates = []
    items = package.manifest_items()
    referenced_ids = package_id_references(package)
    for item in package.resources():
        if (
            item.resource is not None
            and item.media_type in IMAGE_MEDIA
            and item.id not in referenced_ids
            and (cover is None or cover.resource != item.resource)
            and ordinary_manifest_item(items[item.id])
        ):
            candidates.append(item)
    scan = ReferenceScan(
        package,
        reject_external=True,
        count_targets={
            item.resource for item in candidates if item.resource is not None
        },
    )
    scan.run()
    if scan.issues:
        return [], scan.issues
    return [
        item
        for item in candidates
        if item.resource is not None and scan.counts[item.resource] == 1
    ], []


def query_unused(package: Package, request: QueryRequest) -> QueryResult:
    items, issues = unused_images(package)
    if request.resource is not None:
        items = [item for item in items if item.resource == request.resource]
    end = request.offset + request.limit
    page = items[request.offset : end]
    if request.include_digest:
        for item in page:
            if item.resource is not None:
                item.sha256 = member_digest(package.archive, item.resource)
    return QueryResult(
        resources=page,
        issues=issues,
        next_offset=end if end < len(items) else None,
    )


def remove_unused(
    package: Package, operation: ResourceRemove, deletions: set[str]
) -> Change:
    items, issues = unused_images(package)
    if issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Cannot establish unused resource coverage",
            {"issues": issues},
        )
    matches = [item for item in items if item.resource == operation.resource]
    if len(matches) != 1:
        raise EPUBError(
            "REFERENCED_RESOURCE", "Resource is not an eligible unused raster image"
        )
    if member_digest(package.archive, operation.resource) != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Resource digest differs from expectation")
    node = package.manifest_items()[matches[0].id]
    remove_manifest_asset(package, operation.resource, node, deletions)
    return Change(
        field="resource.remove_unused",
        before=operation.expected_sha256,
        after=None,
        resource=operation.resource,
        before_bytes=package.archive.getinfo(operation.resource).file_size,
    )


def rename_anchor(
    package: Package, operation: AnchorRename, overlay: dict[str, bytes]
) -> Change | None:
    if package.version != "3.0" or operation.resource not in {
        document.resource for document in package.documents()
    }:
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Anchor rename requires declared EPUB 3 XHTML"
        )
    if member_digest(package.archive, operation.resource) != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Anchor resource digest differs")
    selectors, shared_ids = stylesheet_scope(package, operation.resource)
    scan = ReferenceScan(
        package,
        anchor=operation,
        reject_external=True,
        external_selectors=selectors,
        shared_ids=shared_ids,
    )
    scan.run()
    if scan.issues or not scan.anchor_found:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Cannot safely rename anchor with unresolved reference coverage",
            {"issues": scan.issues},
        )
    if scan.count != operation.expected_references:
        raise EPUBError("STALE_TARGET", "Anchor reference count differs")
    if operation.expected_id == operation.value:
        return None
    overlay.update(scan.overlay)
    return Change(
        field="content.anchor_rename",
        before=operation.expected_id,
        after=operation.value,
        resource=operation.resource,
        reference_count=scan.count,
    )
