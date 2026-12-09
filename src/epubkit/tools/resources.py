import posixpath
from collections.abc import Callable
from importlib import import_module
from typing import Any, Literal
from urllib.parse import quote, urlsplit

from epubkit.book.archive import check_name, member_digest, read_xml
from epubkit.book.package import FONT_MEDIA, Package, etree, parse_xml, xml_parser
from epubkit.book.paths import resolve_resource
from epubkit.models import (
    Change,
    EPUBError,
    QueryRequest,
    QueryResult,
    ReferenceInfo,
    ResourceInfo,
    ResourceRemove,
    ResourceRename,
)

css: Any = import_module("tinycss2")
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
}


def independent_attribute_selector(tokens: list[Any]) -> bool:
    parts = [token for token in tokens if token.type not in {"whitespace", "comment"}]
    if (
        not parts
        or parts[0].type != "ident"
        or parts[0].value.lower() not in SAFE_SELECTOR_ATTRIBUTES
    ):
        return False
    if len(parts) == 1:
        return True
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
    ):
        self.package = package
        self.rename = rename
        self.request = request
        self.collect_text = collect_text
        self.reject_external = reject_external
        self.counts = dict.fromkeys(count_targets or (), 0)
        self.scanned_count = 0
        self.matched_count = 0
        self.references: list[ReferenceInfo] = []
        self.issues: list[str] = []
        self.overlay: dict[str, bytes] = {}
        self.count = 0

    def issue(self, source: str, reason: str) -> None:
        message = f"{source}: {reason}"
        if message not in self.issues and len(self.issues) < MAX_ISSUES:
            self.issues.append(message)

    def uri(self, source: str, attribute: str, href: str) -> str:
        target = None
        fragment = None
        status: Literal["local", "external", "missing", "unsupported"] = "unsupported"
        try:
            if any(ord(char) <= 32 or ord(char) == 127 for char in href):
                raise ValueError("Whitespace or control character")
            parsed = urlsplit(href)
            fragment = parsed.fragment or None
            if parsed.scheme or parsed.netloc:
                status = "external"
                if self.reject_external:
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
                target = (
                    resolve_resource(source, parsed.path) if parsed.path else source
                )
                status = (
                    "local"
                    if (
                        target in self.package.archive.NameToInfo
                        and not self.package.archive.getinfo(target).is_dir()
                    )
                    else "missing"
                )
                if status == "missing":
                    self.issue(source, f"Missing local resource: {target}")
        except EPUBError, ValueError:
            self.issue(source, f"Unsupported URI in {attribute}")
        if target is not None and target in self.counts and status == "local":
            self.counts[target] += 1
        self.scanned_count += 1
        if self.scanned_count > MAX_REFERENCES:
            raise EPUBError("RESOURCE_LIMIT", "Reference count exceeds limit")
        request = self.request
        if request is not None and (
            request.resource is None or target == request.resource
        ):
            if request.offset <= self.matched_count < request.offset + request.limit:
                self.references.append(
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
            self.rename is not None
            and target == self.rename.resource
            and status == "local"
        ):
            self.count += 1
            relative = posixpath.relpath(
                self.rename.destination, posixpath.dirname(source) or "."
            )
            suffix = href[len(urlsplit(href).path) :]
            return quote(relative, safe="/-._~") + suffix
        return href

    def css_tokens(self, source: str, tokens: list[Any], depth: int = 0) -> bool:
        if depth > 64:
            self.issue(source, "CSS nesting exceeds scan limit")
            return False
        changed = False
        import_pending = False
        for index, token in enumerate(tokens):
            kind = token.type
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
                    source, "css.import" if import_pending else "css.url", old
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
                            source, "css.import" if import_pending else "css.url", old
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
                    }:
                        self.issue(
                            source,
                            f"Unsupported dynamic or string CSS reference: {token.lower_name}",
                        )
                    changed = (
                        self.css_tokens(source, token.arguments, depth + 1) or changed
                    )
            elif kind in {"[] block", "{} block", "() block"}:
                if kind == "[] block" and not independent_attribute_selector(
                    token.content
                ):
                    self.issue(
                        source, "CSS attribute selector may depend on resource URI"
                    )
                changed = self.css_tokens(source, token.content, depth + 1) or changed
            elif import_pending:
                self.issue(source, "Unsupported CSS import")
            import_pending = False
        return changed

    def stylesheet(self, source: str, data: bytes) -> None:
        rules, encoding = css.parse_stylesheet_bytes(data)
        changed = False
        for rule in rules:
            if rule.type == "error":
                self.issue(source, "CSS parse error")
            elif rule.type in {"at-rule", "qualified-rule"}:
                if rule.type == "at-rule" and rule.lower_at_keyword == "namespace":
                    continue
                if rule.type == "at-rule" and rule.lower_at_keyword == "import":
                    lead = css.parse_one_component_value("@import")
                    tokens = [lead, *rule.prelude]
                    dirty = self.css_tokens(source, tokens)
                    if dirty:
                        rule.prelude = tokens[1:]
                    changed = dirty or changed
                else:
                    changed = self.css_tokens(source, rule.prelude) or changed
                if rule.content is not None:
                    changed = self.css_tokens(source, rule.content) or changed
        if changed:
            if encoding.name != "utf-8":
                self.issue(source, "Only UTF-8 stylesheets can be rewritten")
                return
            prefix = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
            self.overlay[source] = prefix + css.serialize(rules).encode("utf-8")

    def inline_css(self, source: str, value: str) -> str:
        tokens = css.parse_component_value_list(value)
        if self.css_tokens(source, tokens):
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
                    new = self.inline_css(source, node.text)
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
                    new = self.uri(source, attribute, value)
                elif attribute == "style" or (
                    namespace == SVG and ("(" in value or "\\" in value)
                ):
                    new = self.inline_css(source, value)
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
                    tree = parse_xml(
                        read_xml(package.archive, resource),
                        xhtml=item.media_type == "application/xhtml+xml",
                        ncx=item.media_type == "application/x-dtbncx+xml",
                        parser=parser,
                    )
                    if self.xml(resource, tree):
                        self.overlay[resource] = etree.tostring(
                            tree, encoding="UTF-8", xml_declaration=True
                        )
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


def query_references(package: Package, request: QueryRequest) -> QueryResult:
    scan = ReferenceScan(package, request=request)
    scan.run()
    end = request.offset + request.limit
    return QueryResult(
        references=scan.references,
        issues=scan.issues,
        next_offset=end if end < scan.matched_count else None,
    )


def rename_resource(
    package: Package,
    operation: ResourceRename,
    overlay: dict[str, bytes],
    renames: dict[str, str],
) -> Change | None:
    source, destination = operation.resource, operation.destination
    check_name(destination)
    matches = [item for item in package.resources() if item.resource == source]
    if len(matches) != 1 or matches[0].media_type not in IMAGE_MEDIA:
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Only uniquely declared raster images can be renamed"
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
            "Destination must preserve the image extension and avoid reserved paths",
        )
    if destination != source and any(
        name.rstrip("/") == destination
        or name.startswith(destination + "/")
        or (not name.endswith("/") and destination.startswith(name + "/"))
        for name in package.archive.NameToInfo
    ):
        raise EPUBError(
            "OUTPUT_CONFLICT", "Destination conflicts with an archive member"
        )
    scan = ReferenceScan(package, operation)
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


def unused_images(package: Package) -> tuple[list[ResourceInfo], list[str]]:
    if package.protected:
        return [], ["Signed or encrypted publication"]
    cover = package.cover()
    candidates = []
    items = package.manifest_items()
    referenced_ids = {
        token
        for node in package.tree.iter()
        if isinstance(node.tag, str)
        for key, value in node.attrib.items()
        if key not in {"id", "{http://www.w3.org/XML/1998/namespace}id"}
        for token in value.replace("#", " ").split()
    }
    for item in package.resources():
        if (
            item.resource is not None
            and item.media_type in IMAGE_MEDIA
            and item.id not in referenced_ids
            and (cover is None or cover.resource != item.resource)
            and set(items[item.id].attrib) == {"id", "href", "media-type"}
            and len(items[item.id]) == 0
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
    node.getparent().remove(node)
    package.dirty = True
    deletions.add(operation.resource)
    return Change(
        field="resource.remove_unused",
        before=operation.expected_sha256,
        after=None,
        resource=operation.resource,
        before_bytes=package.archive.getinfo(operation.resource).file_size,
    )
