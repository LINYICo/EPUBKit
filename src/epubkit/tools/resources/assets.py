import hashlib
from base64 import b64encode
from pathlib import Path

from epubkit.book.archive import MAX_XML_BYTES, member_digest, read_input
from epubkit.book.package import FONT_MEDIA, Package, parse_xml
from epubkit.models import (
    AssetEdit,
    Change,
    EPUBError,
    QueryRequest,
    QueryResult,
    ResourceBytes,
)
from epubkit.tools.css.syntax import css
from epubkit.tools.resources.images import verify_image
from epubkit.tools.resources.references import IMAGE_MEDIA, ReferenceScan

ASSET_EXTENSIONS = {
    "image/png": {".png"},
    "image/jpeg": {".jpg", ".jpeg"},
    "image/gif": {".gif"},
    "image/webp": {".webp"},
    "image/svg+xml": {".svg"},
    "text/css": {".css"},
}


def query_bytes(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource is None or package.protected:
        raise EPUBError(
            "INVALID_TARGET", "Byte query requires an unprotected declared resource"
        )
    matches = [
        item for item in package.resources() if item.resource == request.resource
    ]
    if len(matches) != 1:
        raise EPUBError("INVALID_TARGET", "Expected one declared resource")
    info = package.archive.getinfo(request.resource)
    if request.byte_offset > info.file_size:
        raise EPUBError("INVALID_QUERY", "Byte offset exceeds resource size")
    with package.archive.open(info) as stream:
        stream.seek(request.byte_offset)
        data = stream.read(request.byte_limit)
    end = request.byte_offset + len(data)
    return QueryResult(
        bytes=ResourceBytes(
            resource=request.resource,
            size=info.file_size,
            offset=request.byte_offset,
            data_base64=b64encode(data).decode("ascii"),
            next_byte_offset=end if end < info.file_size else None,
            sha256=member_digest(package.archive, request.resource)
            if request.include_digest
            else None,
        )
    )


def verify_asset(data: bytes, media_type: str) -> None:
    if media_type in IMAGE_MEDIA:
        verify_image(data, media_type)
    elif media_type == "image/svg+xml":
        tree = parse_xml(data)
        if tree.getroot().tag != "{http://www.w3.org/2000/svg}svg":
            raise EPUBError("INVALID_XML", "Expected SVG root")
    elif media_type == "text/css":
        data.decode("utf-8-sig")
        rules, encoding = css.parse_stylesheet_bytes(data)
        if encoding.name != "utf-8" or any(rule.type == "error" for rule in rules):
            raise EPUBError("INVALID_CSS", "Expected valid UTF-8 CSS")
    else:
        raise EPUBError("UNSUPPORTED_TARGET", "Unsupported asset media type")


def edit_asset(
    package: Package,
    operation: AssetEdit,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
    deletions: set[str],
    inputs: list[tuple[Path, str]],
) -> Change | None:
    resource = operation.resource
    if operation.operation == "resource.add":
        if (
            operation.id is None
            or operation.media_type is None
            or operation.expected_sha256 is not None
        ):
            raise EPUBError(
                "INVALID_TARGET", "Addition requires ID and media type only"
            )
        package.require_available_resource_path(resource)
        media_type = operation.media_type
        before = None
    else:
        if (
            operation.id is not None
            or operation.media_type is not None
            or operation.expected_sha256 is None
        ):
            raise EPUBError("INVALID_TARGET", "Existing asset requires its digest")
        matches = [item for item in package.resources() if item.resource == resource]
        if len(matches) != 1 or (
            matches[0].media_type not in ASSET_EXTENSIONS
            and not (
                operation.operation == "resource.remove"
                and matches[0].media_type in FONT_MEDIA
            )
        ):
            raise EPUBError("INVALID_TARGET", "Expected one supported declared asset")
        item = matches[0]
        media_type = item.media_type
        node = package.manifest_items()[item.id]
        cover = package.cover()
        if (
            (cover is not None and cover.resource == resource)
            or set(node.attrib) != {"id", "href", "media-type"}
            or len(node)
        ):
            raise EPUBError(
                "UNSUPPORTED_TARGET", "Asset has special manifest or cover semantics"
            )
        before = member_digest(package.archive, resource)
        if before != operation.expected_sha256:
            raise EPUBError(
                "STALE_TARGET",
                "Asset digest differs from expectation",
                {"actual": {"expected_sha256": before}},
            )
        if operation.operation == "resource.remove":
            if operation.source is not None or operation.sha256 is not None:
                raise EPUBError("INVALID_TARGET", "Removal cannot supply source bytes")
            for other in package.tree.iter():
                if other is node or not isinstance(other.tag, str):
                    continue
                if any(
                    item.id in value.replace("#", " ").split()
                    for value in other.attrib.values()
                ):
                    raise EPUBError(
                        "REFERENCED_RESOURCE", "Asset has package ID references"
                    )
            scan = ReferenceScan(
                package, reject_external=True, count_targets={resource}
            )
            scan.run()
            if scan.issues or scan.counts[resource] != 1:
                raise EPUBError(
                    "REFERENCED_RESOURCE",
                    "Asset has references or incomplete coverage",
                    {"issues": scan.issues},
                )
            node.getparent().remove(node)
            package.dirty = True
            deletions.add(resource)
            return Change(
                field=operation.operation, before=before, after=None, resource=resource
            )
    if Path(resource).suffix.lower() not in ASSET_EXTENSIONS[media_type]:
        raise EPUBError(
            "MEDIA_TYPE_MISMATCH", "Resource extension differs from media type"
        )
    if operation.source is None or operation.sha256 is None:
        raise EPUBError("INVALID_TARGET", "Asset write requires input path and digest")
    source, data = read_input(
        operation.source, operation.sha256, MAX_XML_BYTES, "Asset"
    )
    verify_asset(data, media_type)
    inputs.append((source, operation.sha256))
    after = hashlib.sha256(data).hexdigest()
    if before == after:
        return None
    if operation.operation == "resource.add":
        if operation.id is None:
            raise EPUBError("INVALID_TARGET", "Addition requires ID")
        package.add_manifest_resource(resource, operation.id, media_type)
        additions[resource] = data
    else:
        overlay[resource] = data
    return Change(
        field=operation.operation,
        before=before,
        after=after,
        resource=resource,
        after_bytes=len(data),
    )
