import hashlib
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, UnidentifiedImageError

from epubkit.book.archive import member_digest, read_input, read_xml
from epubkit.book.package import Package, parse_xml
from epubkit.models import Change, CoverReplace, CoverSet, EPUBError, ImageTransform

MAX_IMAGE_BYTES = 32 * 1024**2
MAX_IMAGE_PIXELS = 40_000_000
MEDIA_TYPES = {
    "JPEG": "image/jpeg",
    "PNG": "image/png",
    "GIF": "image/gif",
    "WEBP": "image/webp",
}


def verify_image(data: bytes, expected_media: str) -> None:
    if len(data) > MAX_IMAGE_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Image exceeds byte limit")
    try:
        with Image.open(BytesIO(data)) as image:
            if MEDIA_TYPES.get(image.format or "") != expected_media:
                raise EPUBError(
                    "MEDIA_TYPE_MISMATCH",
                    "Replacement must preserve cover media type or match declared image format",
                )
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise EPUBError("RESOURCE_LIMIT", "Image exceeds pixel limit")
            if getattr(image, "n_frames", 1) != 1:
                raise EPUBError(
                    "UNSUPPORTED_IMAGE", "Animated images are not supported"
                )
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
    ) as exc:
        raise EPUBError("INVALID_IMAGE", "Invalid or unsafe image") from exc


def replace_cover(
    package: Package,
    overlay: dict[str, bytes],
    operation: CoverReplace,
    additions: dict[str, bytes] | None = None,
) -> Change | None:
    cover = package.cover()
    if cover is None or cover.resource != operation.resource:
        raise EPUBError(
            "STALE_TARGET",
            "Declared cover differs from requested resource",
            {"actual": {"resource": cover.resource if cover else None}},
        )
    if cover.resource == "mimetype" or cover.resource.startswith("META-INF/"):
        raise EPUBError("INVALID_COVER", "Reserved resource cannot be a cover")
    current = overlay.get(cover.resource)
    before = (
        hashlib.sha256(current).hexdigest()
        if current is not None
        else member_digest(package.archive, cover.resource)
    )
    if before != operation.expected_sha256:
        raise EPUBError(
            "STALE_TARGET",
            "Cover digest differs from expectation",
            {"actual": {"expected_sha256": before}},
        )
    _, data = read_input(
        operation.image,
        operation.image_sha256,
        MAX_IMAGE_BYTES,
        "Replacement image",
        stale_code="STALE_IMAGE",
    )
    after = operation.image_sha256
    destination = operation.destination
    media_type = operation.media_type
    identifier = operation.id
    if any(value is not None for value in (destination, media_type, identifier)):
        if (
            package.version != "3.0"
            or destination is None
            or media_type is None
            or identifier is None
            or additions is None
        ):
            raise EPUBError(
                "INVALID_COVER", "New cover requires EPUB 3, path, ID and media type"
            )
        from epubkit.tools.resources.assets import ASSET_EXTENSIONS

        if Path(destination).suffix.lower() not in ASSET_EXTENSIONS[media_type]:
            raise EPUBError(
                "MEDIA_TYPE_MISMATCH", "Cover extension differs from format"
            )
        package.require_available_resource_path(destination)
    else:
        destination, media_type = cover.resource, cover.media_type
    if media_type == "image/svg+xml":
        from epubkit.tools.resources.references import ReferenceScan

        tree = parse_xml(data)
        if tree.getroot().tag != "{http://www.w3.org/2000/svg}svg":
            raise EPUBError("INVALID_IMAGE", "Expected SVG cover root")
        scan = ReferenceScan(
            package, reject_external=True, virtual_resources={destination}
        )
        scan.xml(destination, tree)
        if scan.issues:
            raise EPUBError(
                "INCOMPLETE_REFERENCES", "Unsafe SVG cover", {"issues": scan.issues}
            )
    else:
        verify_image(data, media_type)
    if identifier is not None and additions is not None:
        package.add_manifest_resource(destination, identifier, media_type)
        additions[destination] = data
        declare_cover(package, package.manifest_items()[identifier])
        return Change(
            field="cover.replace",
            before=cover.resource,
            after=destination,
            resource=destination,
            after_bytes=len(data),
        )
    if after == before:
        return None
    overlay[cover.resource] = data
    return Change(field="cover", before=before, after=after, resource=cover.resource)


def declare_cover(package: Package, item: Any) -> None:
    if any(node.get("name") == "cover" for node in package.metadata):
        raise EPUBError(
            "UNSUPPORTED_TARGET",
            "Legacy cover metadata requires explicit reconciliation",
        )
    for existing in package.manifest_items().values():
        properties = existing.get("properties", "").split()
        if "cover-image" in properties:
            properties.remove("cover-image")
            if properties:
                existing.set("properties", " ".join(properties))
            else:
                del existing.attrib["properties"]
    if item is not None:
        item.set(
            "properties", " ".join([*item.get("properties", "").split(), "cover-image"])
        )
    package.dirty = True


def set_cover(package: Package, operation: CoverSet) -> Change | None:
    if package.version != "3.0":
        raise EPUBError(
            "UNSUPPORTED_VERSION", "Migrate to EPUB 3.3 before setting cover"
        )
    current = package.cover()
    before = current.resource if current is not None else None
    if before != operation.expected_resource:
        raise EPUBError(
            "STALE_TARGET",
            "Cover declaration differs",
            {"actual": {"expected_resource": before}},
        )
    item = None
    if operation.resource is not None:
        matches = [
            entry
            for entry in package.resources()
            if entry.resource == operation.resource
        ]
        if len(matches) != 1 or matches[0].media_type not in set(
            MEDIA_TYPES.values()
        ) | {"image/svg+xml"}:
            raise EPUBError("INVALID_COVER", "Cover must be a declared image")
        if (
            operation.expected_sha256 is None
            or member_digest(package.archive, operation.resource)
            != operation.expected_sha256
        ):
            raise EPUBError("STALE_TARGET", "New cover digest differs")
        item = package.manifest_items()[matches[0].id]
    elif operation.expected_sha256 is not None:
        raise EPUBError("INVALID_COVER", "Removal does not accept a new image digest")
    if before == operation.resource:
        return None
    declare_cover(package, item)
    return Change(
        field=operation.operation,
        before=before,
        after=operation.resource,
        resource=operation.resource,
    )


def transform_image(
    package: Package, operation: ImageTransform, additions: dict[str, bytes]
) -> Change:
    items = [
        item for item in package.resources() if item.resource == operation.resource
    ]
    if len(items) != 1 or items[0].media_type not in MEDIA_TYPES.values():
        raise EPUBError("INVALID_TARGET", "Expected one declared raster image")
    package.require_available_resource_path(operation.destination)
    extensions = {"png": {".png"}, "jpeg": {".jpg", ".jpeg"}, "webp": {".webp"}}
    if Path(operation.destination).suffix.lower() not in extensions[operation.format]:
        raise EPUBError("INVALID_TARGET", "Destination extension differs from format")
    data = read_xml(package.archive, operation.resource)
    before = hashlib.sha256(data).hexdigest()
    if before != operation.expected_sha256:
        raise EPUBError("STALE_TARGET", "Image digest differs from expectation")
    verify_image(data, items[0].media_type)
    if (operation.width is None) != (operation.height is None):
        raise EPUBError("INVALID_TARGET", "Specify both dimensions or neither")
    lossy = (
        operation.format == "jpeg"
        or operation.quality is not None
        or operation.width is not None
    )
    if lossy and not operation.allow_lossy:
        raise EPUBError(
            "LOSS_NOT_AUTHORIZED",
            "Resize or lossy encoding requires explicit permission",
        )
    if operation.format == "jpeg" and operation.quality is None:
        raise EPUBError("INVALID_TARGET", "JPEG encoding requires explicit quality")
    if operation.format == "png" and operation.quality is not None:
        raise EPUBError("INVALID_TARGET", "PNG encoding does not accept quality")
    losses = []
    try:
        with Image.open(BytesIO(data)) as source:
            if (
                source.mode not in {"RGB", "RGBA", "L"}
                or source.width * source.height > 10000000
            ):
                raise EPUBError(
                    "UNSUPPORTED_IMAGE",
                    "Transform requires simple raster mode and at most ten million pixels",
                )
            metadata = {str(key) for key in source.info}
            if metadata:
                if not operation.allow_metadata_loss:
                    raise EPUBError(
                        "LOSS_NOT_AUTHORIZED",
                        "Image metadata loss requires explicit permission",
                    )
                losses.append(
                    "Ancillary metadata may be removed: " + ", ".join(sorted(metadata))
                )
            if operation.format == "jpeg" and source.mode == "RGBA":
                raise EPUBError(
                    "UNSUPPORTED_IMAGE", "JPEG requires an explicitly flattened image"
                )
            source.load()
            image = source.copy()
            image.info.clear()
            if operation.width is not None and operation.height is not None:
                if operation.width * operation.height > 10000000:
                    raise EPUBError(
                        "RESOURCE_LIMIT", "Transformed image exceeds pixel limit"
                    )
                image = image.resize(
                    (operation.width, operation.height), Image.Resampling.LANCZOS
                )
                losses.append("Raster dimensions explicitly changed")
            buffer = BytesIO()
            if operation.format == "png":
                image.save(buffer, format="PNG", optimize=True)
            elif operation.format == "jpeg":
                image.save(buffer, format="JPEG", quality=operation.quality)
                losses.append("Lossy JPEG encoding")
            elif operation.quality is None:
                image.save(buffer, format="WEBP", lossless=True, exact=True)
            else:
                image.save(buffer, format="WEBP", quality=operation.quality)
                losses.append("Lossy WebP encoding")
            result = buffer.getvalue()
            media = MEDIA_TYPES[operation.format.upper()]
            verify_image(result, media)
            if not lossy:
                with Image.open(BytesIO(result)) as decoded:
                    if (
                        decoded.size != source.size
                        or ImageChops.difference(
                            decoded.convert("RGBA"), source.convert("RGBA")
                        )
                        .convert("RGB")
                        .getbbox()
                        is not None
                        or decoded.convert("RGBA").getchannel("A").tobytes()
                        != source.convert("RGBA").getchannel("A").tobytes()
                    ):
                        raise EPUBError(
                            "INVALID_IMAGE", "Lossless transform changed decoded pixels"
                        )
    except (OSError, ValueError, UnidentifiedImageError) as exc:
        raise EPUBError("INVALID_IMAGE", "Image transform failed") from exc
    package.add_manifest_resource(operation.destination, operation.id, media)
    additions[operation.destination] = result
    return Change(
        field=operation.operation,
        resource=operation.destination,
        before=before,
        after=hashlib.sha256(result).hexdigest(),
        before_bytes=len(data),
        after_bytes=len(result),
        losses=losses,
    )
