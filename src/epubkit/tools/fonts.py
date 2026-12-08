import hashlib
import unicodedata
from importlib import import_module
from io import BytesIO
from typing import Any

from epubkit.book.archive import read_xml
from epubkit.book.package import Package, parse_xml
from epubkit.models import Change, EPUBError, FontInfo, FontSubset, QueryRequest, QueryResult

tt: Any = import_module("fontTools.ttLib")
subset: Any = import_module("fontTools.subset")
css: Any = import_module("tinycss2")

FONT_MEDIA = {
    "font/ttf", "font/otf", "font/woff", "font/woff2", "application/font-woff",
    "application/vnd.ms-opentype", "application/x-font-ttf", "application/x-font-opentype",
    "application/font-sfnt",
}
TEXT_XML = {"application/xhtml+xml", "image/svg+xml", "application/x-dtbncx+xml"}
PASSIVE_MEDIA = FONT_MEDIA | {"image/jpeg", "image/png", "image/gif", "image/webp"}
SUBSET_TABLES = {
    "GlyphOrder", "head", "hhea", "maxp", "OS/2", "hmtx", "cmap", "loca", "glyf",
    "name", "post", "gasp", "cvt ", "fpgm", "prep", "GSUB", "GPOS", "GDEF",
    "kern", "BASE", "vhea", "vmtx",
}
MAX_FONT_BYTES = 32 * 1024**2
MAX_TEXT_BYTES = 128 * 1024**2


def font_data(package: Package, resource: str) -> bytes:
    info = package.archive.getinfo(resource)
    if info.file_size > MAX_FONT_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Font exceeds byte limit")
    with package.archive.open(info) as stream:
        data = stream.read(MAX_FONT_BYTES + 1)
    if len(data) > MAX_FONT_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Font exceeds byte limit")
    return data


def open_font(data: bytes) -> Any:
    if data[:4] == b"ttcf":
        raise EPUBError("UNSUPPORTED_FONT", "Font collections are not supported")
    if data[:4] in {b"wOFF", b"wOF2"} and (
        len(data) < 20 or int.from_bytes(data[16:20], "big") > MAX_FONT_BYTES
    ):
        raise EPUBError("RESOURCE_LIMIT", "Expanded web font exceeds byte limit")
    try:
        return tt.TTFont(BytesIO(data), lazy=True, recalcTimestamp=False)
    except Exception as exc:
        raise EPUBError("INVALID_FONT", "Cannot read font") from exc


def font_format(font: Any) -> str:
    return font.flavor or ("otf" if font.sfntVersion == "OTTO" else "ttf")


def subset_allowed(font: Any) -> bool:
    if (
        "OS/2" not in font or "glyf" not in font or "cmap" not in font
        or font["OS/2"].fsType not in {0, 8}
        or not set(font.keys()).issubset(SUBSET_TABLES)
    ):
        return False
    return all(
        table.isUnicode() and table.format in {0, 4, 6, 10, 12, 13}
        for table in font["cmap"].tables
    )


def inspect_font(resource: str, media_type: str, data: bytes, characters: str | None) -> FontInfo:
    try:
        with open_font(data) as font:
            cmap = font.getBestCmap() or {}
            names = font["name"] if "name" in font else None
            metrics = font["OS/2"] if "OS/2" in font else None
            requested = set(characters or "")
            missing = sorted(char for char in requested if ord(char) not in cmap)
            return FontInfo(
                resource=resource, media_type=media_type, sha256=hashlib.sha256(data).hexdigest(),
                size=len(data), format=font_format(font),
                family=names.getBestFamilyName() if names is not None else None,
                subfamily=names.getBestSubFamilyName() if names is not None else None,
                postscript_name=names.getDebugName(6) if names is not None else None,
                license_description=names.getDebugName(13) if names is not None else None,
                license_url=names.getDebugName(14) if names is not None else None,
                fs_type=metrics.fsType if metrics is not None else None,
                weight=metrics.usWeightClass if metrics is not None else None,
                glyphs=len(font.getGlyphOrder()), mapped_characters=len(cmap),
                variable="fvar" in font, missing_characters=missing,
                covered_characters=len(requested) - len(missing) if characters is not None else None,
                subset_supported=subset_allowed(font),
            )
    except EPUBError:
        raise
    except Exception as exc:
        raise EPUBError("INVALID_FONT", f"Cannot inspect font: {resource}") from exc


def query_fonts(package: Package, request: QueryRequest) -> QueryResult:
    items = [item for item in package.resources() if item.media_type in FONT_MEDIA]
    if request.resource is not None:
        items = [item for item in items if item.resource == request.resource]
        if not items:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared font")
    end = request.offset + request.limit
    result = QueryResult(next_offset=end if end < len(items) else None)
    for item in items[request.offset:end]:
        if item.resource is None:
            result.issues.append(f"{item.id}: {item.issue}")
            continue
        try:
            result.fonts.append(inspect_font(
                item.resource, item.media_type, font_data(package, item.resource), request.characters,
            ))
        except EPUBError as exc:
            result.issues.append(f"{item.resource}: {exc}")
    return result


def retain_characters(package: Package, extra: str) -> set[int]:
    result = set(range(32, 127))
    total = 0

    def add(text: str) -> None:
        for form in ("NFC", "NFD", "NFKC", "NFKD"):
            result.update(map(ord, unicodedata.normalize(form, text)))
        result.update(map(ord, text))
        result.update(map(ord, text.upper()))
        result.update(map(ord, text.lower()))
        result.update(map(ord, text.title()))

    def tokens(values: list[Any]) -> None:
        for token in values:
            if token.type == "error":
                raise EPUBError("INCOMPLETE_COVERAGE", "Malformed CSS")
            value = getattr(token, "value", None)
            if isinstance(value, str):
                add(value)
            if token.type == "function":
                tokens(token.arguments)
            elif token.type in {"[] block", "{} block", "() block"}:
                tokens(token.content)

    def xml(tree: Any) -> None:
        if tree.xpath("//processing-instruction()"):
            raise EPUBError("INCOMPLETE_COVERAGE", "Unanalyzed XML processing instruction")
        for node in tree.iter():
            if not isinstance(node.tag, str):
                if node.tail:
                    add(node.tail)
                continue
            name = node.tag.rsplit("}", 1)[-1]
            if name in {"script", "iframe", "object", "embed", "foreignObject", "animate", "set"}:
                raise EPUBError("INCOMPLETE_COVERAGE", "Dynamic or embedded content is unsupported")
            if node.text:
                add(node.text)
                if name == "style":
                    tokens(css.parse_component_value_list(node.text))
            if node.tail:
                add(node.tail)
            for key, value in node.attrib.items():
                local = key.rsplit("}", 1)[-1].lower()
                if local.startswith("on") or local in {"srcdoc", "srcset"}:
                    raise EPUBError("INCOMPLETE_COVERAGE", "Dynamic or embedded attributes are unsupported")
                add(value)
                if local == "style":
                    tokens(css.parse_component_value_list(value))

    add(extra)
    xml(package.tree)
    from epubkit.tools.resources import ReferenceScan

    scan = ReferenceScan(package)
    scan.run()
    if scan.issues:
        raise EPUBError("INCOMPLETE_COVERAGE", "Unresolved publication references", {"issues": scan.issues})
    for item in package.resources():
        if item.resource is None:
            raise EPUBError("INCOMPLETE_COVERAGE", "Unresolved manifest resource")
        if item.media_type in PASSIVE_MEDIA:
            continue
        total += package.archive.getinfo(item.resource).file_size
        if total > MAX_TEXT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Publication text exceeds scan limit")
        data = read_xml(package.archive, item.resource)
        if item.media_type in TEXT_XML:
            xml(parse_xml(data, xhtml=item.media_type == "application/xhtml+xml",
                          ncx=item.media_type == "application/x-dtbncx+xml"))
        elif item.media_type == "text/css":
            rules, _ = css.parse_stylesheet_bytes(data)
            for rule in rules:
                if rule.type == "error":
                    raise EPUBError("INCOMPLETE_COVERAGE", "Malformed CSS")
                if rule.type in {"qualified-rule", "at-rule"}:
                    tokens(rule.prelude)
                    if rule.content is not None:
                        tokens(rule.content)
        else:
            raise EPUBError("INCOMPLETE_COVERAGE", "Unsupported textual resource")
    return result


def subset_font(package: Package, operation: FontSubset, overlay: dict[str, bytes]) -> Change | None:
    items = [item for item in package.resources() if item.resource == operation.resource]
    if len(items) != 1 or items[0].media_type not in FONT_MEDIA:
        raise EPUBError("INVALID_TARGET", "Expected one declared font resource")
    data = font_data(package, operation.resource)
    before = hashlib.sha256(data).hexdigest()
    if before != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Font digest differs from expectation")
    characters = retain_characters(package, operation.retain_text)
    try:
        with open_font(data) as font:
            if not subset_allowed(font):
                raise EPUBError("UNSUPPORTED_FONT", "Font tables or embedding permissions prohibit supported subsetting")
            original_cmap = font.getBestCmap() or {}
            retained = characters.intersection(original_cmap)
            if not retained:
                raise EPUBError("INCOMPLETE_COVERAGE", "No covered publication characters")
            if len(retained) == len(original_cmap):
                return None
            options = subset.Options()
            options.layout_features = ["*"]
            options.name_IDs = ["*"]
            options.name_languages = ["*"]
            options.name_legacy = True
            options.glyph_names = True
            options.legacy_cmap = True
            options.notdef_outline = True
            worker = subset.Subsetter(options=options)
            worker.populate(unicodes=retained)
            worker.subset(font)
            stream = BytesIO()
            font.save(stream)
            output = stream.getvalue()
            original_format = font_format(font)
        with open_font(output) as verified:
            if font_format(verified) != original_format or not retained.issubset(verified.getBestCmap() or {}):
                raise EPUBError("INVALID_FONT", "Subset failed format or coverage verification")
        if len(output) >= len(data):
            return None
    except EPUBError:
        raise
    except Exception as exc:
        raise EPUBError("INVALID_FONT", "Font subsetting failed") from exc
    overlay[operation.resource] = output
    return Change(
        field="font.subset", before=before, after=hashlib.sha256(output).hexdigest(),
        resource=operation.resource, before_bytes=len(data), after_bytes=len(output),
    )
