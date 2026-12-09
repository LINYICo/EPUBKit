import hashlib
from io import BytesIO

from PIL import Image, UnidentifiedImageError

from epubkit.book.archive import member_digest, read_input
from epubkit.book.package import Package
from epubkit.models import Change, CoverReplace, CoverSet, EPUBError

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
) -> Change | None:
    cover = package.cover()
    if cover is None or cover.resource != operation.resource:
        raise EPUBError(
            "STALE_TARGET", "Declared cover differs from requested resource"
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
        raise EPUBError("STALE_TARGET", "Cover digest differs from expectation")
    _, data = read_input(
        operation.image,
        operation.image_sha256,
        MAX_IMAGE_BYTES,
        "Replacement image",
        stale_code="STALE_IMAGE",
    )
    after = operation.image_sha256
    verify_image(data, cover.media_type)
    if after == before:
        return None
    overlay[cover.resource] = data
    return Change(field="cover", before=before, after=after, resource=cover.resource)


def set_cover(package: Package, operation: CoverSet) -> Change | None:
    if package.version != "3.0":
        raise EPUBError(
            "UNSUPPORTED_VERSION", "Migrate to EPUB 3.3 before setting cover"
        )
    current = package.cover()
    before = current.resource if current is not None else None
    if before != operation.expected_resource:
        raise EPUBError("STALE_TARGET", "Cover declaration differs")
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
    return Change(
        field=operation.operation,
        before=before,
        after=operation.resource,
        resource=operation.resource,
    )
