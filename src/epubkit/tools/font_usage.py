from bisect import bisect_right
from typing import Any
from urllib.parse import urlsplit

from epubkit.book.package import FONT_MEDIA, Package
from epubkit.book.paths import resolve_resource
from epubkit.models import (
    EPUBError,
    FontFaceCoverage,
    FontFaceInfo,
    FontFamilyCoverage,
    FontUsageInfo,
    QueryRequest,
    QueryResult,
)
from epubkit.tools.cascade import CascadeScan
from epubkit.tools.css_selectors import css_uri, meaningful, selector_branches
from epubkit.tools.fonts import inspect_fonts
from epubkit.tools.styles import css, value_text

WIDE = {"initial", "inherit", "unset", "revert", "revert-layer"}
GENERIC = {
    "serif",
    "sans-serif",
    "monospace",
    "cursive",
    "fantasy",
    "system-ui",
    "ui-serif",
    "ui-sans-serif",
    "ui-monospace",
    "ui-rounded",
    "math",
    "emoji",
    "fangsong",
}


def family_names(value: str) -> list[tuple[str, bool]] | None:
    names = []
    for branch in selector_branches(css.parse_component_value_list(value)):
        tokens = meaningful(branch)
        if len(tokens) == 1 and tokens[0].type == "string":
            names.append((tokens[0].value, False))
        elif tokens and all(
            token.type == "ident" and token.lower_value not in WIDE for token in tokens
        ):
            name = " ".join(token.value for token in tokens)
            names.append((name, name.lower() in GENERIC))
        else:
            return None
    return names


def unicode_ranges(value: str) -> list[tuple[int, int]] | None:
    intervals = []
    for branch in selector_branches(css.parse_component_value_list(value)):
        tokens = meaningful(branch)
        if len(tokens) != 1 or tokens[0].type != "unicode-range":
            return None
        start, end = tokens[0].start, tokens[0].end
        if not 0 <= start <= end <= 0x10FFFF:
            return None
        intervals.append((start, end))
        if len(intervals) > 4096:
            raise EPUBError("RESOURCE_LIMIT", "Unicode range count exceeds limit")
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


class FontUsageScan(CascadeScan):
    def __init__(
        self, package: Package, resource: str, path: list[int], request: QueryRequest
    ):
        super().__init__(package, resource, path, "font-family", request.media_context)
        self.faces: list[FontFaceInfo] = []
        self.font_items = [
            item
            for item in package.resources()
            if item.resource is not None and item.media_type in FONT_MEDIA
        ]
        self.font_paths = {item.resource for item in self.font_items}

    def font_face(
        self,
        rule: Any,
        resource: str,
        path: list[int] | None,
        address: tuple[int, ...],
        conditions: tuple[str, ...],
    ) -> None:
        if rule.content is None:
            self.issue(resource, "Invalid font-face rule")
            return
        declarations = css.parse_declaration_list(
            rule.content, skip_whitespace=True, skip_comments=True
        )
        if any(item.type != "declaration" for item in declarations):
            self.issue(resource, "Unsupported font-face declaration")
            return
        descriptors = {
            (
                "font-width" if item.lower_name == "font-stretch" else item.lower_name
            ): value_text(item)
            for item in declarations
            if not item.important
        }
        families = family_names(descriptors.get("font-family", ""))
        if families is None or len(families) != 1 or families[0][1]:
            self.issue(resource, "Unsupported font-face family")
            return
        problems = []
        if any(item.important for item in declarations):
            problems.append("Important descriptor requires review")
        targets = []
        for branch in selector_branches(
            css.parse_component_value_list(descriptors.get("src", ""))
        ):
            tokens = meaningful(branch)
            href = css_uri(tokens[0]) if tokens and tokens[0].type != "string" else None
            if href is None:
                problems.append("Local or unsupported font source")
                continue
            try:
                parsed = urlsplit(href)
                if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
                    raise ValueError("Unsupported font URI")
                target = resolve_resource(resource, href)
            except EPUBError, ValueError:
                problems.append("Unsupported font URI")
                continue
            if target not in self.font_paths:
                problems.append("Source is not a declared font")
                continue
            if target not in self.package.archive.NameToInfo:
                problems.append("Declared font source is missing")
                continue
            targets.append(target)
            if len(tokens) > 1:
                problems.append("Font format or technology hints are not evaluated")
        if not targets:
            problems.append("No supported local font source")
        ranges: list[tuple[int, int]] | None = [(0, 0x10FFFF)]
        if "unicode-range" in descriptors:
            ranges = unicode_ranges(descriptors["unicode-range"])
            if ranges is None:
                problems.append("Unsupported Unicode-range descriptor")
        self.faces.append(
            FontFaceInfo(
                resource=resource,
                path=path,
                rule_path=list(address),
                family=families[0][0],
                descriptors=descriptors,
                font_resources=list(dict.fromkeys(targets)),
                conditions=list(conditions),
                issues=list(dict.fromkeys(problems)),
                unicode_ranges=ranges,
            )
        )
        if len(self.faces) > 10_000:
            raise EPUBError("RESOURCE_LIMIT", "Font face limit exceeded")


def query_font_usage(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource is None or request.path is None:
        raise EPUBError("INVALID_QUERY", "Font usage requires document and node path")
    if request.resource not in {doc.resource for doc in package.documents()}:
        raise EPUBError("INVALID_TARGET", "Expected declared XHTML document")
    scan = FontUsageScan(package, request.resource, request.path, request)
    scan.run()
    families: list[tuple[str, bool]] = []
    seen: set[tuple[str, bool]] = set()
    declarations: set[int] = set()
    for row in scan.candidates:
        if (
            row.declaration.property.lower() != "font-family"
            or row.source_order in declarations
        ):
            continue
        declarations.add(row.source_order)
        names_in_value = family_names(row.declaration.value)
        if row.variable_dependencies or names_in_value is None:
            scan.issue(row.declaration.resource, "Font family candidate is unresolved")
            continue
        for name, generic in names_in_value:
            key = (name.casefold(), generic)
            if key not in seen:
                seen.add(key)
                families.append((name, generic))
    names = {name.casefold() for name, generic in families if not generic}
    faces = [face for face in scan.faces if face.family.casefold() in names]
    node = scan.chain[0].etree_element
    sample = (
        request.characters
        if request.characters is not None
        else (node.text or "") + "".join(child.tail or "" for child in node)
    )
    characters = "".join(sorted({char for char in sample if not char.isspace()}))
    if len(characters) > 10_000:
        raise EPUBError("RESOURCE_LIMIT", "Font sample character limit exceeded")
    issues = list(scan.issues)
    end = request.offset + request.limit
    page = faces[request.offset : end]
    result = QueryResult(
        font_faces=page,
        next_offset=end if end < len(faces) else None,
        issues=issues,
    )
    total = 0
    paths = sorted({path for face in page for path in face.font_resources})
    if len(paths) > 100:
        raise EPUBError("RESOURCE_LIMIT", "Font usage resource count exceeds limit")
    for path in paths:
        total += package.archive.getinfo(path).file_size
        if total > 128 * 1024**2:
            raise EPUBError(
                "RESOURCE_LIMIT", "Font usage inspection byte limit exceeded"
            )
    items = sorted(
        (item for item in scan.font_items if item.resource in paths),
        key=lambda item: item.resource or "",
    )
    if len(items) != len(paths):
        raise EPUBError("INVALID_MANIFEST", "Duplicate font resource declaration")
    if items:
        font = inspect_fonts(package, items, characters)
        result.fonts = font.fonts
        result.issues.extend(font.issues[: 100 - len(result.issues)])
    inspected = {row.resource: set(row.missing_characters) for row in result.fonts}
    if len(characters) * sum(1 + len(face.font_resources) for face in page) > 1_000_000:
        raise EPUBError("RESOURCE_LIMIT", "Font face coverage report exceeds limit")
    covered: dict[str, set[str]] = {}
    sample_chars = set(characters)
    for face in page:
        if face.unicode_ranges is None:
            continue
        starts = [start for start, _ in face.unicode_ranges]
        eligible = set()
        for char in characters:
            index = bisect_right(starts, ord(char)) - 1
            if index >= 0 and ord(char) <= face.unicode_ranges[index][1]:
                eligible.add(char)
        face.eligible_characters = len(eligible)
        face.excluded_characters = [char for char in characters if char not in eligible]
        available = covered.setdefault(face.family.casefold(), set())
        for path in face.font_resources:
            if path not in inspected:
                continue
            missing = eligible & inspected[path]
            available.update(eligible - missing)
            face.coverage.append(
                FontFaceCoverage(
                    resource=path,
                    covered_characters=len(eligible) - len(missing),
                    missing_characters=sorted(missing),
                )
            )
    matched_names = {face.family.casefold() for face in faces}
    unresolved = any(
        generic or name.casefold() not in matched_names for name, generic in families
    )
    if unresolved and len(result.issues) < 100:
        result.issues.append("Generic or non-embedded font coverage is unknown")
    if len(characters) * max(1, len(families)) > 1_000_000:
        raise EPUBError("RESOURCE_LIMIT", "Font family coverage report exceeds limit")
    union: set[str] = set()
    family_coverage = []
    for name, generic in families:
        if generic:
            continue
        available = covered.get(name.casefold(), set())
        union.update(available)
        family_coverage.append(
            FontFamilyCoverage(
                family=name,
                covered_characters=len(available),
                missing_characters=sorted(sample_chars - available),
            )
        )
    result.font_usage = FontUsageInfo(
        families=[name for name, _ in families],
        sample_source="provided" if request.characters is not None else "direct_text",
        character_count=len(characters),
        matching_faces=len(faces),
        family_coverage=family_coverage,
        combined_covered_characters=len(union),
        combined_missing_characters=sorted(sample_chars - union),
        coverage_scope=(
            "all_faces" if request.offset == 0 and end >= len(faces) else "page"
        ),
        status=(
            "partial"
            if result.issues or unresolved or any(face.issues for face in faces)
            else "candidate"
            if faces
            else "unspecified"
        ),
    )
    return result
