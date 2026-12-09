from bisect import bisect_right
from typing import Any
from urllib.parse import urlsplit

from epubkit.book.package import FONT_MEDIA, Package
from epubkit.book.paths import resolve_resource
from epubkit.models import (
    EPUBError,
    FontFaceCoverage,
    FontFaceInfo,
    FontFallbackCandidate,
    FontFallbackSource,
    FontFamilyCoverage,
    FontUsageInfo,
    QueryRequest,
    QueryResult,
)
from epubkit.tools.cascade import CascadeScan
from epubkit.tools.css_selectors import css_uri, meaningful, selector_branches
from epubkit.tools.css_values import WIDE
from epubkit.tools.font_matching import (
    descriptor_match,
    nearest_priority,
    requested_number,
    style_range,
)
from epubkit.tools.fonts import query_fonts
from epubkit.tools.styles import css, value_text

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
        self.font_paths = {
            item.resource
            for item in package.resources()
            if item.resource is not None and item.media_type in FONT_MEDIA
        }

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


def requested_properties(
    package: Package, request: QueryRequest, issues: list[str]
) -> tuple[float | None, str | None, float | None]:
    assert request.resource is not None and request.path is not None
    values: dict[str, str | None] = {}
    for prop in ("font-weight", "font-style", "font-width"):
        scan = CascadeScan(
            package, request.resource, request.path, prop, request.media_context
        )
        scan.run()
        winner = scan.winner(scan.ranked())
        for issue in scan.issues:
            if issue not in issues and len(issues) < 100:
                issues.append(issue)
        value = scan.resolved_value
        if scan.issues or (winner is not None and value is None):
            value = None
        elif winner is None or value == "initial":
            value = "normal"
        values[prop] = value
    weight = requested_number(values["font-weight"], "font-weight")
    width = requested_number(values["font-width"], "font-width")
    style = values["font-style"]
    if style is not None:
        interval = style_range(style)
        if interval is None or interval[1] != interval[2]:
            style = None
    if None in (weight, style, width) and len(issues) < 100:
        issues.append("Requested font descriptors are not fully resolved")
    return weight, style, width


def rank_faces(
    faces: list[FontFaceInfo],
    weight: float | None,
    style: str | None,
    width: float | None,
) -> None:
    groups: dict[str, list[FontFaceInfo]] = {}
    for face in faces:
        groups.setdefault(face.family.casefold(), []).append(face)
    for group in groups.values():
        priorities = [
            nearest_priority(face.descriptors, weight, style, width) for face in group
        ]
        if any(priority is None for priority in priorities):
            continue
        order = {
            priority: index + 1
            for index, priority in enumerate(
                sorted({priority for priority in priorities if priority is not None})
            )
        }
        for face, priority in zip(group, priorities, strict=True):
            assert priority is not None
            face.nearest_rank = order[priority]


def composite_signature(face: FontFaceInfo) -> dict[str, str]:
    return {
        key: value
        for key, value in face.descriptors.items()
        if key not in {"src", "unicode-range"}
    }


def best_group_coverage(
    families: list[tuple[str, bool]],
    faces: list[FontFaceInfo],
    characters: str,
) -> tuple[list[FontFallbackCandidate], list[str], bool]:
    if len(characters) * max(1, len(families)) > 1_000_000:
        raise EPUBError("RESOURCE_LIMIT", "Font fallback report exceeds limit")
    groups: dict[str, list[FontFaceInfo]] = {}
    for face in faces:
        groups.setdefault(face.family.casefold(), []).append(face)
    sample = set(characters)
    remaining = set(sample)
    partial = False
    rows: list[FontFallbackCandidate] = []
    report_size = 0
    for name, generic in families:
        group = [] if generic else groups.get(name.casefold(), [])
        if not group or any(face.nearest_rank is None for face in group):
            rows.append(FontFallbackCandidate(family=name, status="unresolved"))
            partial = True
            continue
        best = [face for face in group if face.nearest_rank == 1]
        available: set[str] = set()
        uncertain = False
        known_sources: list[tuple[FontFaceInfo, str, set[str]]] = []
        for face in reversed(best):
            if (
                face.eligible_characters is None
                or len(face.coverage) != len(face.font_resources)
                or len(face.font_resources) != 1
                or face.issues
            ):
                uncertain = True
            if face.eligible_characters is None:
                continue
            eligible = sample - set(face.excluded_characters)
            for coverage in face.coverage:
                supported = eligible - set(coverage.missing_characters)
                available.update(supported)
                known_sources.append((face, coverage.resource, supported))
        composite = len(best) > 1 and all(
            composite_signature(face) == composite_signature(best[0])
            for face in best
        )
        if len(best) > 1 and not composite:
            uncertain = True
        ordered: list[FontFallbackSource] = []
        if not uncertain:
            assigned: set[str] = set()
            for face, resource, supported in known_sources:
                points = supported - assigned
                assigned.update(points)
                report_size += 1 + len(points)
                if report_size > 1_000_000:
                    raise EPUBError(
                        "RESOURCE_LIMIT", "Font fallback sources exceed limit"
                    )
                ordered.append(
                    FontFallbackSource(
                        resource=resource,
                        stylesheet=face.resource,
                        path=face.path,
                        rule_path=face.rule_path,
                        characters=sorted(points),
                    )
                )
        newly = remaining.intersection(available)
        remaining.difference_update(newly)
        rows.append(
            FontFallbackCandidate(
                family=name,
                status="partial" if uncertain else "candidate",
                best_faces=len(best),
                covered_characters=len(available),
                newly_covered=sorted(newly),
                source_order=(
                    "ambiguous" if uncertain else "composite" if composite else "single"
                ),
                sources=ordered,
            )
        )
        partial = partial or uncertain
    return rows, sorted(remaining), partial


def query_font_usage(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource is None or request.path is None:
        raise EPUBError("INVALID_QUERY", "Font usage requires document and node path")
    if request.resource not in {doc.resource for doc in package.documents()}:
        raise EPUBError("INVALID_TARGET", "Expected declared XHTML document")
    scan = FontUsageScan(package, request.resource, request.path, request)
    scan.run()
    winner = scan.winner(scan.ranked())
    families = family_names(scan.resolved_value or "")
    if families is None:
        if winner is not None:
            scan.issue(request.resource, "Font family candidate is unresolved")
        families = []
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
    weight, style, width = requested_properties(package, request, issues)
    for face in faces:
        face.descriptor_match = descriptor_match(face.descriptors, weight, style, width)
        if face.descriptor_match.status == "unknown":
            face.issues.append("Face descriptor compatibility is unknown")
    rank_faces(faces, weight, style, width)
    end = request.offset + request.limit
    page = faces[request.offset : end]
    result = QueryResult(
        cascade=scan.info(winner),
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
        font = query_fonts(
            package,
            QueryRequest(
                source=request.source,
                kind="fonts",
                resource=path,
                characters=characters,
            ),
        )
        result.fonts.extend(font.fonts)
        result.issues.extend(font.issues[: 100 - len(result.issues)])
    inspected = {font.resource: font for font in result.fonts}
    if len(characters) * sum(1 + len(face.font_resources) for face in page) > 1_000_000:
        raise EPUBError("RESOURCE_LIMIT", "Font face coverage report exceeds limit")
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
        for path in face.font_resources:
            if path not in inspected:
                continue
            missing = sorted(eligible.intersection(inspected[path].missing_characters))
            face.coverage.append(
                FontFaceCoverage(
                    resource=path,
                    covered_characters=len(eligible) - len(missing),
                    missing_characters=missing,
                )
            )
    matched_names = {face.family.casefold() for face in faces}
    unresolved = any(
        generic or name.casefold() not in matched_names for name, generic in families
    )
    if unresolved and len(result.issues) < 100:
        result.issues.append("Generic or non-embedded family fallback requires review")
    covered: dict[str, set[str]] = {}
    for face in page:
        if face.descriptor_match is None or face.descriptor_match.status != "match":
            continue
        if face.eligible_characters is None:
            continue
        eligible = set(characters) - set(face.excluded_characters)
        available = covered.setdefault(face.family.casefold(), set())
        for coverage in face.coverage:
            available.update(eligible - set(coverage.missing_characters))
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
                missing_characters=sorted(set(characters) - available),
            )
        )
    fallback_coverage_issue = bool(result.issues)
    matching = sum(
        face.descriptor_match is not None and face.descriptor_match.status == "match"
        for face in faces
    )
    if matching < len(faces) and len(result.issues) < 100:
        result.issues.append("Nonmatching faces may require font matching or synthesis")
    all_faces = request.offset == 0 and end >= len(faces)
    fallback_rows: list[FontFallbackCandidate] = []
    fallback_missing: list[str] = []
    fallback_partial = False
    if all_faces and families:
        fallback_rows, fallback_missing, fallback_partial = best_group_coverage(
            families, faces, characters
        )
    result.font_usage = FontUsageInfo(
        families=[name for name, _ in families],
        sample_source="provided" if request.characters is not None else "direct_text",
        character_count=len(characters),
        matching_faces=len(faces),
        requested_weight=weight,
        requested_style=style,
        requested_width=width,
        descriptor_matching_faces=matching,
        family_coverage=family_coverage,
        combined_covered_characters=len(union),
        combined_missing_characters=sorted(set(characters) - union),
        coverage_scope="all_faces" if all_faces else "page",
        fallback_status=(
            "unavailable"
            if not all_faces or not families
            else "partial"
            if fallback_partial or fallback_coverage_issue
            else "candidate"
        ),
        fallback_candidates=fallback_rows,
        fallback_missing_characters=fallback_missing,
        status=(
            "partial"
            if result.issues or unresolved or any(face.issues for face in faces)
            else "candidate"
            if faces
            else "unspecified"
        ),
    )
    return result
