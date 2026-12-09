from bisect import bisect_right
from importlib import import_module
from typing import Any
from urllib.parse import urlsplit

from epubkit.book.archive import read_xml
from epubkit.book.package import Package, etree
from epubkit.book.paths import relative_href, resolve_resource
from epubkit.models import EPUBError, FontConvert, FontSubset
from epubkit.tools.content import XHTML, read_document, scoped_node
from epubkit.tools.css_selectors import css_uri, meaningful, selector_branches
from epubkit.tools.resources import ReferenceScan
from epubkit.tools.styles import GROUP_RULES, css, stylesheet_paths

serializer: Any = import_module("tinycss2.serializer")


class FontFaceEditor:
    def __init__(self) -> None:
        self.count = 0

    def edit_face(self, resource: str, declarations: list[Any]) -> bool:
        raise NotImplementedError

    def rules(self, resource: str, rules: list[Any], depth: int = 0) -> bool:
        if depth > 32:
            raise EPUBError("RESOURCE_LIMIT", "Font source nesting exceeds limit")
        changed = False
        for rule in rules:
            if rule.type == "error":
                raise EPUBError("INVALID_CSS", "Stylesheet contains parse errors")
            if rule.type != "at-rule" or rule.content is None:
                continue
            if rule.lower_at_keyword in GROUP_RULES:
                children = css.parse_rule_list(rule.content)
                if self.rules(resource, children, depth + 1):
                    rule.content = css.parse_component_value_list(
                        css.serialize(children)
                    )
                    changed = True
                continue
            if rule.lower_at_keyword != "font-face":
                continue
            declarations = css.parse_declaration_list(rule.content)
            if any(
                item.type not in {"declaration", "comment", "whitespace"}
                for item in declarations
            ):
                raise EPUBError("INVALID_CSS", "Unsupported font-face declaration")
            if self.edit_face(resource, declarations):
                rule.content = css.parse_component_value_list(
                    css.serialize(declarations)
                )
                changed = True
        return changed


class FontSourceMigration(FontFaceEditor):
    def __init__(self, operation: FontConvert, old_format: str, new_format: str):
        super().__init__()
        self.operation = operation
        self.old_format = old_format
        self.new_format = new_format

    def source_list(self, resource: str, tokens: list[Any]) -> bool:
        branches: list[list[int]] = [[]]
        for index, token in enumerate(tokens):
            if token.type == "literal" and token.value == ",":
                branches.append([])
            elif token.type not in {"whitespace", "comment"}:
                branches[-1].append(index)
        changed = False
        for branch in branches:
            if not branch:
                continue
            first = tokens[branch[0]]
            href = css_uri(first) if first.type != "string" else None
            if href is None:
                continue
            try:
                target = resolve_resource(resource, href)
            except EPUBError:
                continue
            if target != self.operation.resource:
                continue
            if len(branch) > 2:
                raise EPUBError("UNSUPPORTED_CSS", "Complex font source hints")
            if len(branch) == 2:
                hint = tokens[branch[1]]
                args = meaningful(hint.arguments) if hint.type == "function" else []
                if (
                    hint.type != "function"
                    or hint.lower_name != "format"
                    or len(args) != 1
                    or args[0].type not in {"string", "ident"}
                    or args[0].value.lower() != self.old_format
                ):
                    raise EPUBError(
                        "UNSUPPORTED_CSS", "Font format hint requires review"
                    )
                tokens[branch[1]] = css.parse_one_component_value(
                    'format("' + self.new_format + '")'
                )
            relative = serializer.serialize_string_value(
                relative_href(resource, self.operation.destination)
            )
            tokens[branch[0]] = css.parse_one_component_value('url("' + relative + '")')
            self.count += 1
            changed = True
        return changed

    def edit_face(self, resource: str, declarations: list[Any]) -> bool:
        dirty = False
        for declaration in declarations:
            if (
                declaration.type == "declaration" and declaration.lower_name == "src"
            ) and self.source_list(resource, declaration.value):
                if declaration.important:
                    raise EPUBError("UNSUPPORTED_CSS", "Important font source")
                dirty = True
        return dirty


def edit_font_sources(
    package: Package,
    font_resource: str,
    expected_references: int | None,
    migration: FontFaceEditor,
    overlay: dict[str, bytes],
) -> int:
    sources: set[str] = set()
    seen = 0

    def collect(
        resource: str,
        attribute: str,
        href: str,
        target: str,
        fragment: str | None,
        origin: Any,
    ) -> str:
        nonlocal seen
        if target != font_resource:
            return href
        if attribute != "css.url" or fragment is not None or not urlsplit(href).path:
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Non-font-source reference requires review"
            )
        sources.add(resource)
        seen += 1
        return href

    scan = ReferenceScan(
        package,
        count_targets={font_resource},
        relocate=collect,
        reject_external=True,
    )
    scan.run()
    if scan.issues or scan.counts[font_resource] != seen + 1:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Cannot safely migrate all font references",
            {"issues": scan.issues},
        )
    if seen != expected_references:
        raise EPUBError("STALE_TARGET", "Font reference count differs from expectation")
    if not seen:
        raise EPUBError("INVALID_TARGET", "No font references to migrate")
    stylesheets = stylesheet_paths(package)
    documents = {doc.resource for doc in package.documents()}
    pending: dict[str, bytes] = {}
    for resource in sorted(sources):
        if resource in stylesheets:
            data = read_xml(package.archive, resource)
            rules, encoding = css.parse_stylesheet_bytes(data)
            if encoding.name != "utf-8":
                raise EPUBError("UNSUPPORTED_CSS", "Font migration requires UTF-8")
            if migration.rules(resource, rules):
                prefix = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
                pending[resource] = prefix + css.serialize(rules).encode("utf-8")
        elif resource in documents:
            tree = read_document(package, resource)
            changed = False
            for node in tree.iter(XHTML + "style"):
                if (
                    not scoped_node(node, "head")
                    or node.get("type", "text/css").strip().lower() != "text/css"
                ):
                    continue
                rules = css.parse_stylesheet(node.text or "")
                if migration.rules(resource, rules):
                    node.text = css.serialize(rules)
                    changed = True
            if changed:
                pending[resource] = etree.tostring(
                    tree, encoding="UTF-8", xml_declaration=True
                )
    if migration.count != seen:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Not every font reference is an editable font source",
        )
    overlay.update(pending)
    return seen


def migrate_font_sources(
    package: Package,
    operation: FontConvert,
    old_format: str,
    new_format: str,
    overlay: dict[str, bytes],
) -> int:
    return edit_font_sources(
        package,
        operation.resource,
        operation.expected_references,
        FontSourceMigration(operation, old_format, new_format),
        overlay,
    )


def codepoint_ranges(points: list[int]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for point in points:
        if not 0 <= point <= 0x10FFFF:
            raise EPUBError("INVALID_FONT", "Invalid mapped Unicode code point")
        if ranges and point == ranges[-1][1] + 1:
            ranges[-1] = (ranges[-1][0], point)
        else:
            ranges.append((point, point))
        if len(ranges) > 4096:
            raise EPUBError(
                "RESOURCE_LIMIT", "Subset Unicode range count exceeds limit"
            )
    return ranges


class FontRangeSync(FontFaceEditor):
    def __init__(self, resource: str, points: set[int]):
        super().__init__()
        self.resource = resource
        self.points = sorted(points)

    def edit_face(self, resource: str, declarations: list[Any]) -> bool:
        from epubkit.tools.font_usage import unicode_ranges

        sources = [
            item
            for item in declarations
            if item.type == "declaration" and item.lower_name == "src"
        ]
        matched = 0
        for source in sources:
            for branch in selector_branches(source.value):
                tokens = meaningful(branch)
                href = (
                    css_uri(tokens[0])
                    if tokens and tokens[0].type != "string"
                    else None
                )
                if href is None:
                    continue
                try:
                    target = resolve_resource(resource, href)
                except EPUBError:
                    continue
                if target == self.resource:
                    matched += 1
        if not matched:
            return False
        if (
            matched != 1
            or len(sources) != 1
            or sources[0].important
            or len(selector_branches(sources[0].value)) != 1
        ):
            raise EPUBError(
                "UNSUPPORTED_CSS", "Expected one local font source per face"
            )
        existing = [
            item
            for item in declarations
            if item.type == "declaration" and item.lower_name == "unicode-range"
        ]
        if len(existing) > 1 or any(item.important for item in existing):
            raise EPUBError("UNSUPPORTED_CSS", "Ambiguous Unicode range descriptor")
        allowed = (
            unicode_ranges(css.serialize(existing[0].value))
            if existing
            else [(0, 0x10FFFF)]
        )
        if allowed is None:
            raise EPUBError("UNSUPPORTED_CSS", "Invalid Unicode range descriptor")
        starts = [start for start, _ in allowed]
        points = []
        for point in self.points:
            index = bisect_right(starts, point) - 1
            if index >= 0 and point <= allowed[index][1]:
                points.append(point)
        if not points:
            raise EPUBError(
                "INCOMPLETE_COVERAGE", "Subset leaves an empty font face range"
            )
        ranges = codepoint_ranges(points)
        self.count += 1
        if ranges == allowed:
            return False
        value = ", ".join(
            f"U+{start:X}" if start == end else f"U+{start:X}-{end:X}"
            for start, end in ranges
        )
        if existing:
            existing[0].value = css.parse_component_value_list(" " + value)
        else:
            declaration = css.parse_one_declaration("unicode-range: " + value)
            declarations.append(declaration)
        return True


def synchronize_font_ranges(
    package: Package,
    operation: FontSubset,
    points: set[int],
    overlay: dict[str, bytes],
) -> int:
    return edit_font_sources(
        package,
        operation.resource,
        operation.expected_references,
        FontRangeSync(operation.resource, points),
        overlay,
    )
