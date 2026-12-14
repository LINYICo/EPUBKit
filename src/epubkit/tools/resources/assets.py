import hashlib
from base64 import b64encode
from pathlib import Path

from epubkit.book import package as opf
from epubkit.book.archive import MAX_XML_BYTES, member_digest, read_input
from epubkit.book.package import Package
from epubkit.models import AssetEdit, Change, EPUBError, QueryRequest, QueryResult, ResourceBytes
from epubkit.models.base import require_target_digest
from epubkit.tools.css.syntax import validate_stylesheet
from epubkit.tools.resources.images import verify_image
from epubkit.tools.resources.references import ReferenceScan


def query_bytes(package: Package, request: QueryRequest) -> QueryResult:
    if request.resource is None or package.protected:
        raise EPUBError("INVALID_TARGET", "Byte query requires an unprotected declared resource")
    package.resources().require(request.resource, "Expected one declared resource")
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
    if media_type in opf.IMAGE_MEDIA:
        verify_image(data, media_type)
    elif media_type == "image/svg+xml":
        tree = opf.parse_xml(data)
        if tree.getroot().tag != "{http://www.w3.org/2000/svg}svg":
            raise EPUBError("INVALID_XML", "Expected SVG root")
    elif media_type == "text/css":
        validate_stylesheet(data)
    else:
        raise EPUBError("UNSUPPORTED_TARGET", "Unsupported asset media type")


def edit_asset(
    package: Package,
    op: AssetEdit,
    overlay: dict[str, bytes],
    additions: dict[str, bytes],
    deletions: set[str],
    inputs: list[tuple[Path, str]],
) -> Change | None:
    resource = op.resource
    if op.operation == "resource.add":
        assert op.media_type is not None
        package.require_available_resource_path(resource)
        media_type = op.media_type
        before = None
    else:
        assert op.expected_sha256 is not None
        media = set(opf.ASSET_EXTENSIONS)
        if op.operation == "resource.remove":
            media.update(opf.FONT_MEDIA)
        items = package.manifest_items()
        resources = package.resources(items)
        item = resources.require(resource, "Expected one supported declared asset", media)
        media_type = item.media_type
        node = items[item.id]
        cover = package.cover()
        if (cover is not None and cover.resource == resource) or not opf.ordinary_manifest_item(
            node
        ):
            raise EPUBError("UNSUPPORTED_TARGET", "Asset has special manifest or cover semantics")
        before = member_digest(package.archive, resource)
        require_target_digest(before, op.expected_sha256, "Asset digest differs from expectation")
        if op.operation == "resource.remove":
            if item.id in opf.package_id_references(package, excluding=(node,), include_ids=True):
                raise EPUBError("REFERENCED_RESOURCE", "Asset has package ID references")
            scan = ReferenceScan(resources, count_targets={resource})
            scan.run()
            scan.require_complete(
                "Asset has references or incomplete coverage",
                complete=scan.counts[resource] == 1,
                code="REFERENCED_RESOURCE",
                total=scan.counts[resource],
            )
            node.getparent().remove(node)
            package.dirty = True
            deletions.add(resource)
            return Change.at(op.operation, resource, before, None)
    if Path(resource).suffix.lower() not in opf.ASSET_EXTENSIONS[media_type]:
        raise EPUBError("MEDIA_TYPE_MISMATCH", "Resource extension differs from media type")
    assert op.source is not None and op.sha256 is not None
    source, data = read_input(op.source, op.sha256, MAX_XML_BYTES, "Asset")
    verify_asset(data, media_type)
    inputs.append((source, op.sha256))
    after = hashlib.sha256(data).hexdigest()
    if before == after:
        return None
    if op.operation == "resource.add":
        assert op.id is not None
        package.add_manifest_resource(resource, op.id, media_type)
        additions[resource] = data
    else:
        overlay[resource] = data
    return Change(
        field=op.operation, before=before, after=after, resource=resource, after_bytes=len(data)
    )
