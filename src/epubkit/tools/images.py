import hashlib
from io import BytesIO
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from epubkit.book.archive import member_digest
from epubkit.book.package import Package
from epubkit.models import Change, CoverReplace, EPUBError

MAX_IMAGE_BYTES = 32 * 1024**2
MAX_IMAGE_PIXELS = 40_000_000
MEDIA_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "GIF": "image/gif", "WEBP": "image/webp"}


def verify_image(data: bytes, expected_media: str) -> None:
    if len(data) > MAX_IMAGE_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Image exceeds byte limit")
    try:
        with Image.open(BytesIO(data)) as image:
            if MEDIA_TYPES.get(image.format or "") != expected_media:
                raise EPUBError("MEDIA_TYPE_MISMATCH", "Replacement must preserve cover media type or match declared image format")
            if image.width * image.height > MAX_IMAGE_PIXELS:
                raise EPUBError("RESOURCE_LIMIT", "Image exceeds pixel limit")
            if getattr(image, "n_frames", 1) != 1:
                raise EPUBError("UNSUPPORTED_IMAGE", "Animated images are not supported")
            image.verify()
        with Image.open(BytesIO(data)) as image:
            image.load()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise EPUBError("INVALID_IMAGE", "Invalid or unsafe image") from exc


def replace_cover(
    package: Package, overlay: dict[str, bytes], operation: CoverReplace,
) -> Change | None:
    cover = package.cover()
    if cover is None or cover.resource != operation.resource:
        raise EPUBError("STALE_TARGET", "Declared cover differs from requested resource")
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
    with Path(operation.image).open("rb") as stream:
        data = stream.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Cover image exceeds byte limit")
    after = hashlib.sha256(data).hexdigest()
    if after != operation.image_sha256:
        raise EPUBError("STALE_IMAGE", "Replacement image digest differs from expectation")
    verify_image(data, cover.media_type)
    if after == before:
        return None
    overlay[cover.resource] = data
    return Change(field="cover", before=before, after=after, resource=cover.resource)
