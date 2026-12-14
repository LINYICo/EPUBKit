import json
from collections.abc import Container
from datetime import UTC, datetime
from importlib import import_module
from io import BytesIO
from typing import Any
from zipfile import ZipFile

from epubkit import models
from epubkit.book.archive import MAX_XML_BYTES, ArchiveView, check_name, has_member, read_xml
from epubkit.book.paths import relative_href, resolve_resource
from epubkit.models import Change, EPUBError
from epubkit.models.base import name_set, reject_if

OCF = "{urn:oasis:names:tc:opendocument:xmlns:container}"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
ARIA_IDREF_ATTRIBUTES = name_set(
    "aria-activedescendant aria-controls aria-describedby aria-details "
    "aria-errormessage aria-flowto aria-labelledby aria-owns"
)
FONT_FORMAT_MEDIA = frozendict(
    {"ttf": "font/ttf", "otf": "font/otf", "woff": "font/woff", "woff2": "font/woff2"}
)
IMAGE_TYPES = frozendict(
    {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }
)
IMAGE_MEDIA = set(IMAGE_TYPES.values())
ASSET_EXTENSIONS = frozendict(
    {
        media: frozenset(suffix for suffix, value in IMAGE_TYPES.items() if value == media)
        for media in IMAGE_MEDIA
    }
    | {"image/svg+xml": frozenset({".svg"}), "text/css": frozenset({".css"})}
)
FONT_MEDIA = set(FONT_FORMAT_MEDIA.values()) | {
    "application/font-woff",
    "application/vnd.ms-opentype",
    "application/x-font-ttf",
    "application/x-font-opentype",
    "application/font-sfnt",
}
etree: Any = import_module("lxml.etree")


def xml_parser() -> Any:
    return etree.XMLParser(
        resolve_entities=False,
        load_dtd=False,
        no_network=True,
        recover=False,
        huge_tree=False,
        remove_blank_text=False,
        remove_comments=False,
        remove_pis=False,
        strip_cdata=False,
    )


def parse_xml(data: bytes, *, xhtml: bool = False, ncx: bool = False, parser: Any = None) -> Any:
    if parser is None:
        parser = xml_parser()
    try:
        tree = etree.parse(BytesIO(data), parser)
    except etree.XMLSyntaxError as exc:
        line, column = exc.position
        raise EPUBError("INVALID_XML", str(exc), {"line": line, "column": column}) from exc
    if tree.docinfo.doctype:
        info = tree.docinfo
        allowed = {
            (None, None),
            ("-//W3C//DTD XHTML 1.1//EN", "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd"),
            (
                "-//W3C//DTD XHTML 1.0 Strict//EN",
                "http://www.w3.org/TR/xhtml1/DTD/xhtml1-strict.dtd",
            ),
            (
                "-//W3C//DTD XHTML 1.0 Transitional//EN",
                "http://www.w3.org/TR/xhtml1/DTD/xhtml1-transitional.dtd",
            ),
        }
        system_url = info.system_url
        if system_url is not None and system_url.startswith("https://www.w3.org/"):
            system_url = "http://" + system_url.removeprefix("https://")
        if (
            not (
                (xhtml and info.root_name == "html" and (info.public_id, system_url) in allowed)
                or (
                    ncx
                    and info.root_name == "ncx"
                    and (info.public_id, info.system_url)
                    == (
                        "-//NISO//DTD ncx 2005-1//EN",
                        "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd",
                    )
                )
            )
            or (info.internalDTD is not None and info.internalDTD.entities())
            or next(tree.iter(etree.Entity), None) is not None
        ):
            raise EPUBError(
                "UNSUPPORTED_XML",
                "Unsupported DTD or unresolved entity",
                {
                    "root_name": info.root_name,
                    "public_id": (info.public_id or "")[:512],
                    "system_id": (info.system_url or "")[:512],
                },
            )
    return tree


def read_resource_xml(archive: ZipFile | ArchiveView, resource: str, *, ncx: bool = False) -> Any:
    try:
        return parse_xml(read_xml(archive, resource), ncx=ncx)
    except EPUBError as exc:
        exc.details = {"resource": resource, **(exc.details or {})}
        raise


def xml_bytes(root: Any) -> bytes:
    data = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
    reject_if(len(data) > MAX_XML_BYTES, "RESOURCE_LIMIT", "XML exceeds byte limit")
    return data


def detach_node(node: Any) -> None:
    parent = node.getparent()
    if node.tail:
        previous = node.getprevious()
        if previous is None:
            parent.text = (parent.text or "") + node.tail
        else:
            previous.tail = (previous.tail or "") + node.tail
    parent.remove(node)
    node.tail = None


class Package:
    def __init__(self, archive: ZipFile | ArchiveView):
        container = read_resource_xml(archive, "META-INF/container.xml")
        roots = container.findall(f"{OCF}rootfiles/{OCF}rootfile")
        reject_if(len(roots) != 1, "UNSUPPORTED_ROOTFILES", "Exactly one rootfile is required")
        path = roots[0].get("full-path")
        reject_if(not path, "INVALID_PACKAGE", "Missing rootfile path")
        check_name(path)
        self.path = path
        self.tree = read_resource_xml(archive, path)
        root = self.tree.getroot()
        reject_if(root.tag != OPF + "package", "INVALID_PACKAGE", "Invalid OPF package element")
        self.version = root.get("version", "")
        if self.version not in ("2.0", "3.0"):
            raise EPUBError("UNSUPPORTED_VERSION", f"Unsupported OPF version: {self.version}")
        metadata = root.findall(OPF + "metadata")
        reject_if(len(metadata) != 1, "INVALID_PACKAGE", "Exactly one metadata element is required")
        self.metadata = metadata[0]
        self.archive = archive
        self.dirty = False
        self.protected = any(
            has_member(archive, name)
            for name in ("META-INF/encryption.xml", "META-INF/signatures.xml")
        )

    def manifest_resource(self, item: Any) -> str:
        xml_base = "{http://www.w3.org/XML/1998/namespace}base"
        if item.get(xml_base) is not None or any(
            node.get(xml_base) is not None for node in item.iterancestors()
        ):
            raise EPUBError("UNSUPPORTED_URI", "Manifest item has or inherits xml:base")
        href = item.get("href")
        reject_if(not href, "INVALID_MANIFEST", "Manifest item is missing href")
        resource = resolve_resource(self.path, href)
        if (
            resource == self.path
            or resource == "mimetype"
            or resource.startswith("META-INF/")
            or not has_member(self.archive, resource, file_only=True)
        ):
            raise EPUBError("INVALID_MANIFEST", "Invalid or missing manifest resource")
        return resource

    def resource_path_allowed(self, resource: str) -> bool:
        return not (
            resource.endswith("/")
            or resource == self.path
            or resource == "mimetype"
            or resource.startswith("META-INF/")
            or any(ord(char) < 32 or ord(char) == 127 for char in resource)
        )

    def require_available_resource_path(
        self, resource: str, *, replacing: str | None = None
    ) -> None:
        candidate = resource.casefold()
        for name in self.archive.namelist():
            existing = name.casefold()
            if name == replacing and existing == candidate:
                continue
            if (
                existing.rstrip("/") == candidate
                or existing.startswith(candidate + "/")
                or (not existing.endswith("/") and candidate.startswith(existing + "/"))
            ):
                raise EPUBError("OUTPUT_CONFLICT", "Destination conflicts with an archive member")

    def add_manifest_resource(self, resource: str, identifier: str, media_type: str) -> None:
        check_name(resource)
        if not self.resource_path_allowed(resource):
            raise EPUBError("INVALID_TARGET", "Invalid new resource path")
        self.require_available_resource_path(resource)
        root = self.tree.getroot()
        manifests = root.findall(OPF + "manifest")
        reject_if(len(manifests) != 1, "INVALID_MANIFEST", "Expected one manifest")
        if identifier in root.xpath("//@id | //@xml:id"):
            raise EPUBError("OUTPUT_CONFLICT", "Resource ID already exists")
        if any(
            node.get("{http://www.w3.org/XML/1998/namespace}base") is not None
            for node in (root, manifests[0])
        ):
            raise EPUBError("UNSUPPORTED_URI", "Manifest inherits xml:base")
        if any(item.issue is not None for item in self.resources()):
            raise EPUBError("INVALID_MANIFEST", "Unresolved existing manifest resource")
        etree.SubElement(
            manifests[0],
            OPF + "item",
            id=identifier,
            href=relative_href(self.path, resource),
            attrib={"media-type": media_type},
        )
        self.dirty = True

    def manifest_items(self) -> dict[str, Any]:
        items: dict[str, Any] = {}
        for item in self.tree.getroot().findall(f"{OPF}manifest/{OPF}item"):
            identifier = item.get("id")
            if not identifier or identifier in items:
                raise EPUBError("INVALID_MANIFEST", "Missing or duplicate manifest ID")
            items[identifier] = item
        return items

    def resources(self, items: dict[str, Any] | None = None) -> list[models.ResourceInfo]:
        result = []
        if items is None:
            items = self.manifest_items()
        for identifier, item in items.items():
            resource = None
            issue = None
            try:
                resource = self.manifest_resource(item)
            except EPUBError as exc:
                issue = str(exc)
            result.append(
                models.ResourceInfo(
                    id=identifier,
                    href=item.get("href", ""),
                    media_type=item.get("media-type", ""),
                    resource=resource,
                    issue=issue,
                    properties=item.get("properties", "").split(),
                )
            )
        return result

    def require_resource(
        self,
        resource: str,
        message: str,
        media: Container[str] | None = None,
        *,
        code: str = "INVALID_TARGET",
        inventory: list[models.ResourceInfo] | None = None,
    ) -> models.ResourceInfo:
        if inventory is None:
            inventory = self.resources()
        matches = [item for item in inventory if item.resource == resource]
        if len(matches) != 1 or (media is not None and matches[0].media_type not in media):
            raise EPUBError(code, message)
        return matches[0]

    def resource_paths(self, media: Container[str] | None = None) -> set[str]:
        return {
            item.resource
            for item in self.resources()
            if item.resource is not None and (media is None or item.media_type in media)
        }

    def spine_node(self) -> Any:
        nodes = self.tree.getroot().findall(OPF + "spine")
        reject_if(len(nodes) != 1, "INVALID_SPINE", "Expected one spine")
        return nodes[0]

    def reading_order(self, items: dict[str, Any] | None = None) -> list[models.SpineEntry]:
        if items is None:
            items = self.manifest_items()
        result = []
        for node in self.spine_node().findall(OPF + "itemref"):
            identifier = node.get("idref")
            if identifier not in items:
                raise EPUBError("INVALID_SPINE", "Spine references an unknown manifest ID")
            resource = self.manifest_resource(items[identifier])
            linear = node.get("linear", "yes")
            reject_if(linear not in ("yes", "no"), "INVALID_SPINE", "Invalid linear attribute")
            result.append(
                models.SpineEntry(
                    idref=identifier,
                    resource=resource,
                    linear=linear == "yes",
                    properties=node.get("properties", "").split(),
                )
            )
        return result

    def reorder(self, op: models.SpineReorder) -> Change | None:
        current = [entry.idref for entry in self.reading_order()]
        if current != op.expected:
            raise EPUBError(
                "STALE_TARGET",
                "Spine order differs from expectation",
                {"actual": {"expected": current}},
            )
        if len(set(current)) != len(current):
            raise EPUBError("AMBIGUOUS_SPINE", "Repeated spine IDs cannot be reordered")
        if len(op.order) != len(current) or set(op.order) != set(current):
            raise EPUBError("INVALID_ORDER", "New spine order must be an exact permutation")
        if current == op.order:
            return None
        spine = self.spine_node()
        nodes = spine.findall(OPF + "itemref")
        if any(isinstance(child.tag, str) and child.tag != OPF + "itemref" for child in spine):
            raise EPUBError("UNSUPPORTED_SPINE", "Spine contains unknown elements")
        if (spine.text or "").strip() or any((child.tail or "").strip() for child in spine):
            raise EPUBError("UNSUPPORTED_SPINE", "Spine contains non-whitespace text")
        by_id = {node.get("idref"): node for node in nodes}
        ordered = iter(by_id[identifier] for identifier in op.order)
        children = [next(ordered) if child.tag == OPF + "itemref" else child for child in spine]
        spine[:] = children
        self.dirty = True
        return Change(field="spine.order", before=json.dumps(current), after=json.dumps(op.order))

    def documents(self) -> list[models.DocumentInfo]:
        result = []
        paths = set()
        ids = set()
        for item in self.tree.getroot().findall(f"{OPF}manifest/{OPF}item"):
            if item.get("media-type") != "application/xhtml+xml":
                continue
            resource = self.manifest_resource(item)
            identifier = item.get("id")
            if not identifier or identifier in ids or resource in paths:
                raise EPUBError("INVALID_MANIFEST", "Missing or duplicate XHTML manifest entry")
            ids.add(identifier)
            paths.add(resource)
            result.append(models.DocumentInfo(id=identifier, resource=resource))
        return result

    def document_paths(self) -> set[str]:
        return {doc.resource for doc in self.documents()}

    def cover(self) -> models.CoverInfo | None:
        items = self.tree.getroot().findall(f"{OPF}manifest/{OPF}item")
        if self.version == "3.0":
            matches = [
                item for item in items if "cover-image" in item.get("properties", "").split()
            ]
        else:
            declarations = [
                node for node in self.metadata.findall(OPF + "meta") if node.get("name") == "cover"
            ]
            if not declarations:
                return None
            if len(declarations) != 1 or not declarations[0].get("content"):
                raise EPUBError("AMBIGUOUS_COVER", "Invalid EPUB 2 cover declaration")
            matches = [item for item in items if item.get("id") == declarations[0].get("content")]
            reject_if(not matches, "INVALID_COVER", "Cover manifest item is missing")
        if not matches:
            return None
        reject_if(len(matches) != 1, "AMBIGUOUS_COVER", "Expected one declared cover")
        item = matches[0]
        media_type = item.get("media-type")
        reject_if(not media_type, "INVALID_COVER", "Cover is missing media type")
        resource = self.manifest_resource(item)
        return models.CoverInfo(resource=resource, media_type=media_type)

    def inspect(self, sha256: str | None = None, cover_digest: bool = False) -> models.Inspection:
        fields: dict[str, list[str]] = {}
        for node in self.metadata:
            if isinstance(node.tag, str) and node.tag.startswith(DC):
                fields.setdefault(node.tag[len(DC) :], []).append("".join(node.itertext()))
        cover = None
        cover_issue = None
        try:
            cover = self.cover()
            if cover is not None and cover_digest:
                from epubkit.book.archive import member_digest

                cover.sha256 = member_digest(self.archive, cover.resource)
        except EPUBError as exc:
            cover_issue = str(exc)
        return models.Inspection(
            version=self.version,
            package=self.path,
            metadata=fields,
            sha256=sha256,
            protected=self.protected,
            cover=cover,
            cover_issue=cover_issue,
        )

    def metadata_target(self, field: str, expected: str) -> Any:
        candidates = self.metadata.findall(DC + field)
        nodes = [node for node in candidates if "".join(node.itertext()) == expected]
        if len(nodes) != 1 or len(nodes[0]):
            raise EPUBError(
                "AMBIGUOUS_TARGET",
                "Expected exactly one plain-text metadata match",
                {
                    "actual": {
                        "candidate_values": [
                            "".join(node.itertext())[:1000] for node in candidates[:20]
                        ],
                        "candidate_count": len(candidates),
                    }
                },
            )
        return nodes[0]

    def replace(self, op: models.MetadataReplace) -> Change | None:
        node = self.metadata_target(op.field, op.expected)
        if op.field in {"title", "language"} and not op.value.strip():
            raise EPUBError("INVALID_METADATA", "Required metadata cannot be blank")
        if op.value == op.expected:
            return None
        node.text = op.value
        self.dirty = True
        return Change(field=op.field, before=op.expected, after=op.value)

    def add(self, op: models.MetadataAdd) -> Change:
        if op.field in {"title", "language"} and not op.value.strip():
            raise EPUBError("INVALID_METADATA", "Required metadata cannot be blank")
        nodes = self.metadata.findall(DC + op.field)
        if len(nodes) != op.expected_count:
            raise EPUBError(
                "STALE_TARGET",
                "Metadata count differs from expectation",
                {"actual": {"expected_count": len(nodes)}},
            )
        if any("".join(node.itertext()) == op.value for node in nodes):
            raise EPUBError("DUPLICATE_VALUE", "Metadata value already exists")
        dc_nodes = [
            node for node in self.metadata if isinstance(node.tag, str) and node.tag.startswith(DC)
        ]
        position = self.metadata.index(dc_nodes[-1]) + 1 if dc_nodes else 0
        node = etree.Element(DC + op.field)
        node.text = op.value
        self.metadata.insert(position, node)
        self.dirty = True
        return Change(field=op.field, before=None, after=op.value)

    def remove(self, op: models.MetadataRemove) -> Change:
        node = self.metadata_target(op.field, op.expected)
        if (
            node.get("id") is not None
            or node.get("{http://www.w3.org/XML/1998/namespace}id") is not None
        ):
            raise EPUBError(
                "REFERENCED_METADATA", "Identified metadata requires reference analysis"
            )
        if op.field in ("title", "language") and len(self.metadata.findall(DC + op.field)) == 1:
            raise EPUBError("REQUIRED_METADATA", "Cannot remove the last required metadata value")
        detach_node(node)
        self.dirty = True
        return Change(field=op.field, before=op.expected, after=None)

    def serialize_changed(self) -> tuple[bytes, Change | None]:
        change = None
        if self.version == "3.0":
            nodes = self.metadata.xpath(
                "./opf:meta[@property='dcterms:modified' and not(@refines)]",
                namespaces={"opf": OPF[1:-1]},
            )
            if len(nodes) != 1 or len(nodes[0]):
                raise EPUBError("INVALID_PACKAGE", "Expected one plain-text dcterms:modified")
            before = nodes[0].text or ""
            after = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            nodes[0].text = after
            if before != after:
                change = Change(field="dcterms:modified", before=before, after=after)
        return xml_bytes(self.tree), change


def ordinary_manifest_item(node: Any) -> bool:
    return set(node.attrib) == {"id", "href", "media-type"} and not len(node)


def package_id_references(
    package: Package, *, excluding: tuple[Any, ...] = (), include_ids: bool = False
) -> set[str]:
    return {
        token
        for node in package.tree.iter()
        if node not in excluding and isinstance(node.tag, str)
        for key, value in node.attrib.items()
        if include_ids or key not in {"id", "{http://www.w3.org/XML/1998/namespace}id"}
        for token in value.replace("#", " ").split()
    }
