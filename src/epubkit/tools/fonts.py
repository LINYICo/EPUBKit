import hashlib
import unicodedata
from importlib import import_module
from io import BytesIO
from math import isfinite
from pathlib import Path
from typing import Any, Literal

from epubkit.book.archive import read_input, read_xml
from epubkit.book.package import DC, FONT_MEDIA, OCF, Package, parse_xml
from epubkit.book.paths import relative_href, resolve_resource
from epubkit.models import (
    Change,
    EPUBError,
    FontAxisInfo,
    FontConvert,
    FontDeobfuscate,
    FontEmbed,
    FontInfo,
    FontInstanceInfo,
    FontInstantiate,
    FontReferenceInfo,
    FontReplace,
    FontSubset,
    QueryRequest,
    QueryResult,
)

tt: Any = import_module("fontTools.ttLib")
subset: Any = import_module("fontTools.subset")

SUBSET_TABLES = {
    "GlyphOrder",
    "head",
    "hhea",
    "maxp",
    "OS/2",
    "hmtx",
    "cmap",
    "loca",
    "glyf",
    "name",
    "post",
    "gasp",
    "cvt ",
    "fpgm",
    "prep",
    "GSUB",
    "GPOS",
    "GDEF",
    "kern",
    "vhea",
    "vmtx",
}
VARIATION_TABLES = {"fvar", "gvar", "STAT", "avar"}
MAX_FONT_BYTES = 32 * 1024**2


def font_data(package: Package, resource: str) -> bytes:
    info = package.archive.getinfo(resource)
    if info.file_size > MAX_FONT_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Font exceeds byte limit")
    with package.archive.open(info) as stream:
        data = stream.read(info.file_size + 1)
    if len(data) != info.file_size:
        raise EPUBError("INVALID_ARCHIVE", "Font size differs from ZIP member")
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


def outline_type(font: Any) -> Literal["truetype", "cff", "cff2", "unknown"]:
    outlines = {"glyf", "CFF ", "CFF2"}.intersection(font.keys())
    if outlines == {"glyf"}:
        return "truetype"
    if outlines == {"CFF "}:
        return "cff"
    if outlines == {"CFF2"}:
        return "cff2"
    return "unknown"


def supported_variable(font: Any) -> bool:
    tables = set(font.keys())
    if (
        outline_type(font) != "truetype"
        or not {"fvar", "gvar", "STAT"}.issubset(tables)
        or not tables.issubset(SUBSET_TABLES | VARIATION_TABLES)
    ):
        return False
    if "avar" in font and font["avar"].majorVersion != 1:
        return False
    return bool(font["fvar"].axes)


def subset_allowed(font: Any) -> bool:
    outline = outline_type(font)
    tables = set(font.keys())
    if (
        "OS/2" not in font
        or "cmap" not in font
        or font["OS/2"].fsType not in {0, 8}
        or outline not in {"truetype", "cff"}
    ):
        return False
    if outline == "truetype":
        if "fvar" in font:
            if not supported_variable(font):
                return False
        elif not tables.issubset(SUBSET_TABLES):
            return False
    else:
        allowed = (SUBSET_TABLES - {"glyf", "loca", "cvt ", "fpgm", "prep", "gasp"}) | {
            "CFF ",
            "VORG",
        }
        if not tables.issubset(allowed):
            return False
        cff = font["CFF "].cff
        if cff.major != 1 or len(cff.topDictIndex) != 1:
            return False
        top = cff.topDictIndex[0]
        if hasattr(top, "ROS") or hasattr(top, "FDArray"):
            return False
    return all(
        table.isUnicode() and table.format in {0, 4, 6, 10, 12, 13}
        for table in font["cmap"].tables
    )


def variation_info(font: Any) -> tuple[list[FontAxisInfo], list[FontInstanceInfo]]:
    if "fvar" not in font:
        return [], []
    table = font["fvar"]
    if len(table.axes) > 64 or len(table.instances) > 4096:
        raise EPUBError("RESOURCE_LIMIT", "Font variation metadata exceeds limit")
    names = font.get("name", None)
    axes = []
    bounds: dict[str, tuple[float, float]] = {}
    for axis in table.axes:
        tag = str(axis.axisTag)
        low, default, high = (
            float(axis.minValue),
            float(axis.defaultValue),
            float(axis.maxValue),
        )
        if (
            len(tag) != 4
            or tag in bounds
            or not all(isfinite(value) for value in (low, default, high))
            or not low <= default <= high
        ):
            raise EPUBError("INVALID_FONT", "Invalid variation axis")
        bounds[tag] = (low, high)
        axes.append(
            FontAxisInfo(
                tag=tag,
                name=names.getDebugName(axis.axisNameID) if names is not None else None,
                minimum=low,
                default=default,
                maximum=high,
                hidden=bool(axis.flags & 1),
            )
        )
    instances = []
    for instance in table.instances:
        coordinates = {
            str(tag): float(value) for tag, value in instance.coordinates.items()
        }
        if coordinates.keys() != bounds.keys() or any(
            not isfinite(value) or not bounds[tag][0] <= value <= bounds[tag][1]
            for tag, value in coordinates.items()
        ):
            raise EPUBError("INVALID_FONT", "Invalid named instance coordinates")
        instances.append(
            FontInstanceInfo(
                name=(
                    names.getDebugName(instance.subfamilyNameID)
                    if names is not None
                    else None
                ),
                postscript_name=(
                    names.getDebugName(instance.postscriptNameID)
                    if names is not None and instance.postscriptNameID != 0xFFFF
                    else None
                ),
                coordinates=coordinates,
            )
        )
    return axes, instances


def inspect_font(
    resource: str, media_type: str, data: bytes, characters: str | None
) -> FontInfo:
    try:
        with open_font(data) as font:
            cmap = font.getBestCmap() or {}
            names = font.get("name", None)
            metrics = font.get("OS/2", None)
            requested = set(characters or "")
            missing = sorted(char for char in requested if ord(char) not in cmap)
            axes, instances = variation_info(font)
            return FontInfo(
                resource=resource,
                media_type=media_type,
                sha256=hashlib.sha256(data).hexdigest(),
                size=len(data),
                format=font_format(font),
                family=names.getBestFamilyName() if names is not None else None,
                subfamily=names.getBestSubFamilyName() if names is not None else None,
                postscript_name=names.getDebugName(6) if names is not None else None,
                license_description=names.getDebugName(13)
                if names is not None
                else None,
                license_url=names.getDebugName(14) if names is not None else None,
                fs_type=metrics.fsType if metrics is not None else None,
                weight=metrics.usWeightClass if metrics is not None else None,
                width_class=metrics.usWidthClass if metrics is not None else None,
                italic=bool(metrics.fsSelection & 1) if metrics is not None else None,
                oblique=(
                    bool(metrics.fsSelection & 512)
                    if metrics is not None and metrics.version >= 4
                    else None
                ),
                glyphs=len(font.getGlyphOrder()),
                mapped_characters=len(cmap),
                variable="fvar" in font,
                outline=outline_type(font),
                axes=axes,
                instances=instances,
                missing_characters=missing,
                covered_characters=len(requested) - len(missing)
                if characters is not None
                else None,
                subset_supported=subset_allowed(font),
                instantiate_supported=supported_variable(font)
                and subset_allowed(font),
            )
    except EPUBError:
        raise
    except Exception as exc:
        raise EPUBError("INVALID_FONT", f"Cannot inspect font: {resource}") from exc


ENCRYPTION = "META-INF/encryption.xml"
ENC = "{http://www.w3.org/2001/04/xmlenc#}"
IDPF = "http://www.idpf.org/2008/embedding"


def obfuscation_entries(package: Package) -> tuple[str, set[str]]:
    if "META-INF/signatures.xml" in package.archive.NameToInfo:
        raise EPUBError("PROTECTED_BOOK", "Signed publications are not supported")
    data = read_xml(package.archive, ENCRYPTION)
    tree = parse_xml(data)
    root = tree.getroot()
    if root.tag != OCF + "encryption" or root.attrib or not len(root):
        raise EPUBError("PROTECTED_BOOK", "Unknown encryption container")
    declared = {
        item.resource
        for item in package.resources()
        if item.resource is not None and item.media_type in FONT_MEDIA
    }
    resources: set[str] = set()
    if tree.xpath("//processing-instruction() | //comment()"):
        raise EPUBError(
            "PROTECTED_BOOK", "Encryption extensions require explicit analysis"
        )
    for entry in root:
        if (
            entry.tag != ENC + "EncryptedData"
            or entry.attrib
            or len(entry) != 2
            or entry[0].tag != ENC + "EncryptionMethod"
            or entry[1].tag != ENC + "CipherData"
            or dict(entry[0].attrib) != {"Algorithm": IDPF}
            or len(entry[0])
            or entry[1].attrib
            or len(entry[1]) != 1
        ):
            raise EPUBError(
                "PROTECTED_BOOK", "Only standard IDPF font obfuscation is supported"
            )
        reference = entry[1][0]
        if (
            reference.tag != ENC + "CipherReference"
            or len(reference)
            or set(reference.attrib) != {"URI"}
        ):
            raise EPUBError("PROTECTED_BOOK", "Unknown encryption reference")
        resource = resolve_resource("container.xml", reference.get("URI"))
        if resource not in declared or resource in resources:
            raise EPUBError(
                "PROTECTED_BOOK", "Obfuscation must target unique declared fonts"
            )
        resources.add(resource)
    if any(
        (node.text or "").strip() or (node.tail or "").strip() for node in tree.iter()
    ):
        raise EPUBError("PROTECTED_BOOK", "Unexpected encryption content")
    return hashlib.sha256(data).hexdigest(), resources


def idpf_key(package: Package) -> bytes:
    identifier = package.tree.getroot().get("unique-identifier")
    nodes = [
        node
        for node in package.metadata.findall(DC + "identifier")
        if node.get("id") == identifier and not len(node)
    ]
    if not identifier or len(nodes) != 1 or not nodes[0].text:
        raise EPUBError(
            "INVALID_METADATA", "Obfuscation requires one primary identifier"
        )
    value = nodes[0].text.translate(str.maketrans("", "", " \t\r\n"))
    if not value:
        raise EPUBError("INVALID_METADATA", "Empty obfuscation identifier")
    return hashlib.sha1(value.encode("utf-8"), usedforsecurity=False).digest()


def transform_obfuscation(data: bytes, key: bytes) -> bytes:
    boundary = min(1040, len(data))
    return (
        bytes(
            value ^ key[index % len(key)] for index, value in enumerate(data[:boundary])
        )
        + data[boundary:]
    )


def remove_obfuscation(
    package: Package,
    operation: FontDeobfuscate,
    overlay: dict[str, bytes],
    deletions: set[str],
) -> list[Change]:
    if ENCRYPTION not in package.archive.NameToInfo:
        raise EPUBError("STALE_TARGET", "Missing font obfuscation declaration")
    checksum, resources = obfuscation_entries(package)
    if checksum != operation.encryption_sha256 or resources != set(operation.fonts):
        raise EPUBError("STALE_TARGET", "Obfuscation declaration or font set differs")
    key = idpf_key(package)
    changes = []
    total = 0
    for resource in sorted(resources):
        original = font_data(package, resource)
        if hashlib.sha256(original).hexdigest() != operation.fonts[resource]:
            raise EPUBError("STALE_TARGET", "Obfuscated font digest differs")
        decoded = transform_obfuscation(original, key)
        try:
            with open_font(decoded) as font:
                require_embedding(font)
                if "DSIG" in font:
                    raise EPUBError("UNSUPPORTED_FONT", "Signed font is not supported")
        except EPUBError:
            raise
        except Exception as exc:
            raise EPUBError("INVALID_FONT", "Cannot verify decoded font") from exc
        total += len(decoded)
        if total > 128 * 1024**2:
            raise EPUBError("RESOURCE_LIMIT", "Decoded fonts exceed transaction limit")
        overlay[resource] = decoded
        changes.append(
            Change(
                field=operation.operation,
                before=operation.fonts[resource],
                after=hashlib.sha256(decoded).hexdigest(),
                resource=resource,
                before_bytes=len(original),
                after_bytes=len(decoded),
            )
        )
    deletions.add(ENCRYPTION)
    changes.append(
        Change(
            field="font.obfuscation_manifest",
            before=checksum,
            after=None,
            resource=ENCRYPTION,
        )
    )
    return changes


def query_fonts(package: Package, request: QueryRequest) -> QueryResult:
    items = [item for item in package.resources() if item.media_type in FONT_MEDIA]
    if request.resource is not None:
        items = [item for item in items if item.resource == request.resource]
        if not items:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared font")
    end = request.offset + request.limit
    result = QueryResult(next_offset=end if end < len(items) else None)
    obfuscated: set[str] = set()
    key = b""
    if package.protected:
        try:
            result.encryption_sha256, obfuscated = obfuscation_entries(package)
            key = idpf_key(package)
        except (EPUBError, KeyError) as exc:
            result.issues.append(str(exc))
            return result
    for item in items[request.offset : end]:
        if item.resource is None:
            result.issues.append(f"{item.id}: {item.issue}")
            continue
        try:
            data = font_data(package, item.resource)
            encoded = item.resource in obfuscated
            row = inspect_font(
                item.resource,
                item.media_type,
                transform_obfuscation(data, key) if encoded else data,
                request.characters,
            )
            if encoded:
                row.sha256 = hashlib.sha256(data).hexdigest()
                row.obfuscation = "idpf"
            result.fonts.append(row)
        except EPUBError as exc:
            result.issues.append(f"{item.resource}: {exc}")
    return result


def query_font_references(package: Package, request: QueryRequest) -> QueryResult:
    from epubkit.book.archive import member_digest
    from epubkit.tools.resources import ReferenceScan

    items = [
        item
        for item in package.resources()
        if item.media_type in FONT_MEDIA and item.resource is not None
    ]
    if request.resource is not None:
        items = [item for item in items if item.resource == request.resource]
        if not items:
            raise EPUBError("INVALID_TARGET", "Resource is not a declared font")
    targets = {item.resource for item in items if item.resource is not None}
    scan = ReferenceScan(package, count_targets=targets, reject_external=True)
    scan.run()
    issues = list(scan.issues)
    if package.protected and len(issues) < 100:
        issues.append("Protected publication requires review")
    manifest = package.manifest_items()
    idrefs = {
        token
        for node in package.tree.iter()
        if isinstance(node.tag, str)
        for key, value in node.attrib.items()
        if key not in {"id", "{http://www.w3.org/XML/1998/namespace}id"}
        for token in value.replace("#", " ").split()
    }
    end = request.offset + request.limit
    result = QueryResult(issues=issues, next_offset=end if end < len(items) else None)
    for item in items[request.offset : end]:
        resource = item.resource
        assert resource is not None
        node = manifest[item.id]
        count = scan.counts[resource]
        if resource not in package.archive.NameToInfo:
            continue
        ordinary = set(node.attrib) == {"id", "href", "media-type"} and not len(node)
        referenced = count > 1 or item.id in idrefs
        incomplete = bool(issues) or count < 1
        result.font_references.append(
            FontReferenceInfo(
                resource=resource,
                sha256=member_digest(package.archive, resource),
                status=(
                    "partial"
                    if incomplete
                    else "referenced"
                    if referenced
                    else "unreferenced"
                ),
                reference_count=max(0, count - 1),
                package_id_reference=item.id in idrefs,
                removable_candidate=not incomplete and not referenced and ordinary,
            )
        )
    return result


def retain_characters(package: Package, extra: str) -> set[int]:
    from epubkit.tools.resources import ReferenceScan

    result = set(range(32, 127))

    def add(text: str) -> None:
        result.update(map(ord, text))
        for form in ("NFC", "NFD", "NFKC", "NFKD"):
            result.update(map(ord, unicodedata.normalize(form, text)))
        result.update(map(ord, text.upper()))
        result.update(map(ord, text.lower()))
        result.update(map(ord, text.title()))

    add(extra)
    scan = ReferenceScan(package, collect_text=add)
    scan.run()
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_COVERAGE",
            "Unresolved publication references",
            {"issues": scan.issues},
        )
    return result


def subset_font(
    package: Package, operation: FontSubset, overlay: dict[str, bytes]
) -> Change | None:
    if operation.synchronize_unicode_range != (
        operation.expected_references is not None
    ):
        raise EPUBError(
            "INVALID_TARGET", "Range synchronization requires reference count"
        )
    items = [
        item for item in package.resources() if item.resource == operation.resource
    ]
    if len(items) != 1 or items[0].media_type not in FONT_MEDIA:
        raise EPUBError("INVALID_TARGET", "Expected one declared font resource")
    data = font_data(package, operation.resource)
    before = hashlib.sha256(data).hexdigest()
    if before != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Font digest differs from expectation")
    try:
        with open_font(data) as font:
            if not subset_allowed(font):
                raise EPUBError(
                    "UNSUPPORTED_FONT",
                    "Font tables or embedding permissions prohibit supported subsetting",
                )
            characters = retain_characters(package, operation.retain_text)
            original_cmap = dict(font.getBestCmap() or {})
            original_outline = outline_type(font)
            original_format = font_format(font)
            original_flags = font["OS/2"].fsType
            original_variations = variation_info(font)
            original_variable = "fvar" in font
            all_mapped = set().union(*(table.cmap for table in font["cmap"].tables))
            characters.update(
                point
                for point in all_mapped
                if 0 <= point <= 0x10FFFF
                and (
                    unicodedata.category(chr(point))[0] in {"M", "P", "Z"}
                    or unicodedata.category(chr(point)) == "Cf"
                )
            )
            retained = characters.intersection(original_cmap)
            if not retained:
                raise EPUBError(
                    "INCOMPLETE_COVERAGE", "No covered publication characters"
                )
            requested = characters.intersection(all_mapped)
            if not requested.issubset(original_cmap):
                raise EPUBError(
                    "UNSUPPORTED_FONT", "Inconsistent Unicode cmap coverage"
                )
            if len(retained) == len(all_mapped):
                return None
            options = subset.Options()
            options.layout_features = ["*"]
            options.name_IDs = ["*"]
            options.name_languages = ["*"]
            options.name_legacy = True
            options.glyph_names = True
            options.legacy_cmap = True
            options.legacy_kern = True
            options.notdef_outline = True
            worker = subset.Subsetter(options=options)
            worker.populate(unicodes=retained)
            worker.subset(font)
            stream = BytesIO()
            font.save(stream)
            output = stream.getvalue()
        if len(output) > MAX_FONT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Subset font exceeds byte limit")
        with open_font(output) as verified:
            verified_cmap = verified.getBestCmap() or {}
            if (
                font_format(verified) != original_format
                or outline_type(verified) != original_outline
                or "OS/2" not in verified
                or verified["OS/2"].fsType != original_flags
                or not retained.issubset(verified_cmap)
                or (
                    original_variable
                    and (
                        not supported_variable(verified)
                        or variation_info(verified) != original_variations
                    )
                )
                or (
                    original_outline == "cff"
                    and any(
                        verified_cmap.get(point) != original_cmap[point]
                        for point in retained
                    )
                )
            ):
                raise EPUBError(
                    "INVALID_FONT", "Subset failed format or coverage verification"
                )
            mapped = set().union(*(table.cmap for table in verified["cmap"].tables))
        if len(output) >= len(data):
            return None
    except EPUBError:
        raise
    except Exception as exc:
        raise EPUBError("INVALID_FONT", "Font subsetting failed") from exc
    references = None
    if operation.synchronize_unicode_range:
        from epubkit.tools.font_migration import synchronize_font_ranges

        references = synchronize_font_ranges(package, operation, mapped, overlay)
    overlay[operation.resource] = output
    return Change(
        field="font.subset",
        before=before,
        after=hashlib.sha256(output).hexdigest(),
        resource=operation.resource,
        reference_count=references,
        before_bytes=len(data),
        after_bytes=len(output),
    )


FONT_FORMAT_MEDIA = {
    "ttf": "font/ttf",
    "otf": "font/otf",
    "woff": "font/woff",
    "woff2": "font/woff2",
}
CSS_FORMAT = {"ttf": "truetype", "otf": "opentype", "woff": "woff", "woff2": "woff2"}


def external_font(path: str, expected: str) -> bytes:
    _, data = read_input(
        path, expected, MAX_FONT_BYTES, "External font", stale_code="STALE_FONT"
    )
    return data


def require_embedding(font: Any) -> None:
    if "OS/2" not in font or font["OS/2"].fsType not in {0, 8, 256, 264}:
        raise EPUBError("FONT_PERMISSION", "Font embedding permissions are unsupported")
    if "cmap" not in font or not font.getBestCmap():
        raise EPUBError("INVALID_FONT", "Font has no Unicode cmap")
    if font.sfntVersion not in {"\x00\x01\x00\x00", "OTTO", "true"}:
        raise EPUBError("UNSUPPORTED_FONT", "Unsupported font outline format")
    font.ensureDecompiled()


def replace_font(
    package: Package, operation: FontReplace, overlay: dict[str, bytes]
) -> Change | None:
    items = [
        item for item in package.resources() if item.resource == operation.resource
    ]
    if len(items) != 1 or items[0].media_type not in FONT_MEDIA:
        raise EPUBError("INVALID_TARGET", "Expected one declared font resource")
    original = font_data(package, operation.resource)
    before = hashlib.sha256(original).hexdigest()
    if before != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Font digest differs from expectation")
    data = external_font(operation.font, operation.font_sha256)
    try:
        with open_font(original) as old, open_font(data) as new:
            require_embedding(new)
            if (
                font_format(old) != font_format(new)
                or old.sfntVersion != new.sfntVersion
            ):
                raise EPUBError(
                    "MEDIA_TYPE_MISMATCH",
                    "Replacement must preserve font format and outline type",
                )
            if not set(old.getBestCmap() or {}).issubset(new.getBestCmap() or {}):
                raise EPUBError(
                    "INCOMPLETE_COVERAGE", "Replacement lacks original Unicode coverage"
                )
            if any(table.format == 14 for table in old["cmap"].tables):
                raise EPUBError(
                    "UNSUPPORTED_FONT",
                    "Variation sequence coverage needs separate analysis",
                )
            if ("fvar" in old) != ("fvar" in new) or "fvar" in old:
                raise EPUBError(
                    "UNSUPPORTED_FONT", "Variable font replacement is not supported"
                )
    except EPUBError:
        raise
    except Exception as exc:
        raise EPUBError("INVALID_FONT", "Cannot verify replacement font") from exc
    if data == original:
        return None
    overlay[operation.resource] = data
    return Change(
        field="font.replace",
        before=before,
        after=operation.font_sha256,
        resource=operation.resource,
        before_bytes=len(original),
        after_bytes=len(data),
    )


def convert_font(data: bytes, format: str) -> bytes:
    try:
        with open_font(data) as font:
            require_embedding(font)
            if font_format(font) == format:
                return data
            outline = "otf" if font.sfntVersion == "OTTO" else "ttf"
            if format in {"ttf", "otf"} and format != outline:
                raise EPUBError(
                    "UNSUPPORTED_FONT", "Conversion cannot change outline type"
                )
            if "DSIG" in font:
                raise EPUBError("UNSUPPORTED_FONT", "Signed fonts cannot be converted")
            if "fvar" in font:
                raise EPUBError(
                    "UNSUPPORTED_FONT", "Variable font conversion is not supported"
                )
            original_cmap = dict(font.getBestCmap() or {})
            glyph_count = len(font.getGlyphOrder())
            font.flavor = format if format in {"woff", "woff2"} else None
            stream = BytesIO()
            font.save(stream, reorderTables=False)
            converted = stream.getvalue()
        if len(converted) > MAX_FONT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Converted font exceeds byte limit")
        with open_font(converted) as verified:
            if (
                font_format(verified) != format
                or set(verified.getBestCmap() or {}) != set(original_cmap)
                or len(verified.getGlyphOrder()) != glyph_count
            ):
                raise EPUBError("INVALID_FONT", "Converted font failed verification")
        return converted
    except EPUBError:
        raise
    except Exception as exc:
        raise EPUBError("INVALID_FONT", "Font conversion failed") from exc


def embed_font(
    package: Package,
    operation: FontEmbed,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
) -> Change:
    if package.version != "3.0":
        raise EPUBError(
            "UNSUPPORTED_VERSION", "Font embedding currently requires EPUB 3"
        )
    if Path(operation.resource).suffix.lower() != "." + operation.format:
        raise EPUBError("INVALID_TARGET", "Font extension must match requested format")
    items = [
        item for item in package.resources() if item.resource == operation.stylesheet
    ]
    if len(items) != 1 or items[0].media_type != "text/css":
        raise EPUBError("INVALID_TARGET", "Expected one declared external stylesheet")
    stylesheet = read_xml(package.archive, operation.stylesheet)
    if hashlib.sha256(stylesheet).hexdigest() != operation.stylesheet_sha256:
        raise EPUBError("STALE_TARGET", "Stylesheet digest differs from expectation")
    css: Any = import_module("tinycss2")
    serializer: Any = import_module("tinycss2.serializer")
    rules, encoding = css.parse_stylesheet_bytes(stylesheet)
    if encoding.name != "utf-8" or any(rule.type == "error" for rule in rules):
        raise EPUBError(
            "UNSUPPORTED_CSS", "Embedding requires a valid UTF-8 stylesheet"
        )
    if not operation.family.strip() or any(
        ord(char) < 32 or ord(char) == 127 for char in operation.family
    ):
        raise EPUBError("INVALID_CSS", "Invalid font family")
    font_bytes = convert_font(
        external_font(operation.font, operation.font_sha256), operation.format
    )
    family = serializer.serialize_string_value(operation.family)
    href = serializer.serialize_string_value(
        relative_href(operation.stylesheet, operation.resource)
    )
    rule = (
        '\n@font-face { font-family: "'
        + family
        + '"; src: url("'
        + href
        + '") format("'
        + CSS_FORMAT[operation.format]
        + '"); font-weight: '
        + str(operation.weight)
        + "; font-style: "
        + operation.style
        + "; }\n"
    )
    updated = stylesheet + rule.encode("utf-8")
    parsed, _ = css.parse_stylesheet_bytes(updated)
    significant = [
        item for item in parsed if item.type not in {"whitespace", "comment"}
    ]
    original = [item for item in rules if item.type not in {"whitespace", "comment"}]
    expected = css.parse_one_rule(rule.strip())
    if (
        len(significant) != len(original) + 1
        or css.serialize(significant[:-1]) != css.serialize(original)
        or css.serialize([significant[-1]]) != css.serialize([expected])
    ):
        raise EPUBError("INVALID_CSS", "Cannot append a separate font-face rule safely")
    package.add_manifest_resource(
        operation.resource, operation.id, FONT_FORMAT_MEDIA[operation.format]
    )
    overlay[operation.stylesheet] = updated
    additions[operation.resource] = font_bytes
    return Change(
        field="font.embed",
        before=None,
        after=hashlib.sha256(font_bytes).hexdigest(),
        resource=operation.resource,
        after_bytes=len(font_bytes),
    )


def convert_embedded_font(
    package: Package,
    operation: FontConvert,
    additions: dict[str, bytes],
    overlay: dict[str, bytes],
) -> Change:
    items = [
        item for item in package.resources() if item.resource == operation.resource
    ]
    if len(items) != 1 or items[0].media_type not in FONT_MEDIA:
        raise EPUBError("INVALID_TARGET", "Expected one declared font")
    if Path(operation.destination).suffix.lower() != "." + operation.format:
        raise EPUBError("INVALID_TARGET", "Destination extension differs from format")
    if any(
        name.casefold() == operation.destination.casefold()
        for name in package.archive.NameToInfo
    ):
        raise EPUBError("OUTPUT_CONFLICT", "Destination must be a new resource")
    data = font_data(package, operation.resource)
    before = hashlib.sha256(data).hexdigest()
    if before != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Font digest differs from expectation")
    converted = convert_font(data, operation.format)
    references = None
    if operation.migrate_references:
        from epubkit.tools.font_migration import migrate_font_sources

        if operation.expected_references is None:
            raise EPUBError("INVALID_TARGET", "Expected font reference count required")
        with open_font(data) as original:
            old_format = CSS_FORMAT[font_format(original)]
        references = migrate_font_sources(
            package, operation, old_format, CSS_FORMAT[operation.format], overlay
        )
    elif operation.expected_references is not None:
        raise EPUBError("INVALID_TARGET", "Reference count requires migration mode")
    package.add_manifest_resource(
        operation.destination, operation.id, FONT_FORMAT_MEDIA[operation.format]
    )
    additions[operation.destination] = converted
    return Change(
        field=operation.operation,
        resource=operation.destination,
        before=before,
        after=hashlib.sha256(converted).hexdigest(),
        reference_count=references,
        before_bytes=len(data),
        after_bytes=len(converted),
    )


def instantiate_embedded_font(
    package: Package, operation: FontInstantiate, additions: dict[str, bytes]
) -> Change:
    items = [
        item for item in package.resources() if item.resource == operation.resource
    ]
    if len(items) != 1 or items[0].media_type not in FONT_MEDIA:
        raise EPUBError("INVALID_TARGET", "Expected one declared font")
    if any(
        name.casefold() == operation.destination.casefold()
        for name in package.archive.NameToInfo
    ):
        raise EPUBError("OUTPUT_CONFLICT", "Destination must be a new resource")
    data = font_data(package, operation.resource)
    before = hashlib.sha256(data).hexdigest()
    if before != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Font digest differs from expectation")
    try:
        with open_font(data) as font:
            if not supported_variable(font) or not subset_allowed(font):
                raise EPUBError("UNSUPPORTED_FONT", "Unsupported variable font tables")
            axes, _ = variation_info(font)
            coordinates = operation.coordinates
            if coordinates.keys() != {axis.tag for axis in axes}:
                raise EPUBError("INVALID_TARGET", "Specify every variation axis")
            if any(
                not isfinite(coordinates[axis.tag])
                or not axis.minimum <= coordinates[axis.tag] <= axis.maximum
                for axis in axes
            ):
                raise EPUBError(
                    "INVALID_TARGET", "Variation coordinate outside axis bounds"
                )
            format = font_format(font)
            if Path(operation.destination).suffix.lower() != "." + format:
                raise EPUBError(
                    "INVALID_TARGET", "Destination extension differs from format"
                )
            cmap = set(font.getBestCmap() or {})
            glyph_count = len(font.getGlyphOrder())
            flags = font["OS/2"].fsType
            instancer = import_module("fontTools.varLib.instancer")
            instancer.instantiateVariableFont(
                font,
                coordinates,
                inplace=True,
                static=True,
                updateFontNames=True,
            )
            stream = BytesIO()
            font.save(stream)
            output = stream.getvalue()
        if len(output) > MAX_FONT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Instantiated font exceeds byte limit")
        with open_font(output) as verified:
            if (
                font_format(verified) != format
                or outline_type(verified) != "truetype"
                or {"fvar", "gvar", "avar"}.intersection(verified.keys())
                or set(verified.getBestCmap() or {}) != cmap
                or len(verified.getGlyphOrder()) != glyph_count
                or verified["OS/2"].fsType != flags
            ):
                raise EPUBError("INVALID_FONT", "Static instance failed verification")
            require_embedding(verified)
    except EPUBError:
        raise
    except Exception as exc:
        raise EPUBError("INVALID_FONT", "Font instantiation failed") from exc
    package.add_manifest_resource(
        operation.destination, operation.id, FONT_FORMAT_MEDIA[format]
    )
    additions[operation.destination] = output
    return Change(
        field=operation.operation,
        resource=operation.destination,
        before=before,
        after=hashlib.sha256(output).hexdigest(),
        before_bytes=len(data),
        after_bytes=len(output),
    )
