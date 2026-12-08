from datetime import UTC, datetime
from importlib import import_module
from io import BytesIO
from typing import Any
from zipfile import ZipFile

from epubkit.book.archive import check_name, read_xml
from epubkit.models import Change, EPUBError, Inspection, MetadataReplace

OCF = "{urn:oasis:names:tc:opendocument:xmlns:container}"
OPF = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"
etree: Any = import_module("lxml.etree")


def parse_xml(data: bytes) -> Any:
    parser = etree.XMLParser(
        resolve_entities=False, load_dtd=False, no_network=True,
        recover=False, huge_tree=False, remove_blank_text=False,
        remove_comments=False, remove_pis=False, strip_cdata=False,
    )
    try:
        tree = etree.parse(BytesIO(data), parser)
    except etree.XMLSyntaxError as exc:
        raise EPUBError("INVALID_XML", str(exc)) from exc
    if tree.docinfo.doctype:
        raise EPUBError("UNSUPPORTED_XML", "DTD-bearing package XML is not supported")
    return tree


class Package:
    def __init__(self, archive: ZipFile):
        container = parse_xml(read_xml(archive, "META-INF/container.xml"))
        roots = container.findall(f"{OCF}rootfiles/{OCF}rootfile")
        if len(roots) != 1:
            raise EPUBError("UNSUPPORTED_ROOTFILES", "Exactly one rootfile is required")
        path = roots[0].get("full-path")
        if not path:
            raise EPUBError("INVALID_PACKAGE", "Missing rootfile path")
        check_name(path)
        self.path = path
        self.tree = parse_xml(read_xml(archive, path))
        root = self.tree.getroot()
        if root.tag != OPF + "package":
            raise EPUBError("INVALID_PACKAGE", "Invalid OPF package element")
        self.version = root.get("version", "")
        if self.version not in ("2.0", "3.0"):
            raise EPUBError("UNSUPPORTED_VERSION", f"Unsupported OPF version: {self.version}")
        metadata = root.findall(OPF + "metadata")
        if len(metadata) != 1:
            raise EPUBError("INVALID_PACKAGE", "Exactly one metadata element is required")
        self.metadata = metadata[0]
        self.protected = bool(
            {"META-INF/encryption.xml", "META-INF/signatures.xml"} & set(archive.namelist())
        )

    def inspect(self, sha256: str | None = None) -> Inspection:
        fields: dict[str, list[str]] = {}
        for node in self.metadata:
            if isinstance(node.tag, str) and node.tag.startswith(DC):
                fields.setdefault(node.tag[len(DC):], []).append("".join(node.itertext()))
        return Inspection(
            version=self.version, package=self.path,
            metadata=fields, sha256=sha256, protected=self.protected,
        )

    def replace(self, operation: MetadataReplace) -> Change | None:
        nodes = [
            node for node in self.metadata.findall(DC + operation.field)
            if "".join(node.itertext()) == operation.expected
        ]
        if len(nodes) != 1 or len(nodes[0]):
            raise EPUBError("AMBIGUOUS_TARGET", "Expected exactly one plain-text metadata match")
        if operation.value == operation.expected:
            return None
        nodes[0].text = operation.value
        return Change(field=operation.field, before=operation.expected, after=operation.value)

    def serialize_changed(self) -> tuple[bytes, Change | None]:
        change = None
        if self.version == "3.0":
            nodes = self.metadata.xpath("./opf:meta[@property='dcterms:modified' and not(@refines)]",
                                        namespaces={"opf": OPF[1:-1]})
            if len(nodes) != 1 or len(nodes[0]):
                raise EPUBError("INVALID_PACKAGE", "Expected one plain-text dcterms:modified")
            before = nodes[0].text or ""
            after = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            nodes[0].text = after
            if before != after:
                change = Change(field="dcterms:modified", before=before, after=after)
        data = etree.tostring(self.tree, encoding="UTF-8", xml_declaration=True)
        return data, change
