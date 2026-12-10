import json
import os
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import Any
from zipfile import ZIP_DEFLATED, ZipFile

from epubkit.book.archive import (
    check_archive,
    digest,
    open_regular,
    path_digest,
    read_xml,
)
from epubkit.book.package import Package, etree
from epubkit.models import EPUBError, ExportRequest, ExportResult
from epubkit.publication.atomic import output_path, sync_directory
from epubkit.tools.content.document import XHTML, eligible, parse_document
from epubkit.tools.resources.references import ReferenceScan

MAX_EXPORT_BYTES = 128 * 1024**2
BLOCKS = {
    "p",
    "div",
    "section",
    "article",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "pre",
    "blockquote",
    "tr",
    "hr",
}
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
EPUB_TYPE = "{http://www.idpf.org/2007/ops}type"


def plain_text(tree: Any) -> str:
    body = tree.getroot().find(XHTML + "body")
    parts = []
    for event, node in etree.iterwalk(body, events=("start", "end")):
        if not isinstance(node.tag, str):
            continue
        if event == "start" and eligible(node):
            if node.tag == XHTML + "br":
                parts.append("\n")
            if node.text:
                parts.append(node.text)
        if event == "end" and node is not body:
            if eligible(node) and node.tag[len(XHTML) :] in BLOCKS:
                parts.append("\n")
            if node.tail and eligible(node.getparent()):
                parts.append(node.tail)
    return "".join(parts)


def select_resources(package: Package, request: ExportRequest) -> list[str]:
    declared = {doc.resource for doc in package.documents()}
    if request.resource is not None:
        if request.resource not in declared:
            raise EPUBError(
                "INVALID_TARGET", "Export requires a declared XHTML resource"
            )
        return [request.resource]
    if request.format in {"html", "xhtml"}:
        raise EPUBError(
            "INVALID_TARGET", "Markup export requires one explicit XHTML resource"
        )
    resources = [entry.resource for entry in package.reading_order() if entry.linear]
    if not resources or any(resource not in declared for resource in resources):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Text export requires a linear XHTML spine"
        )
    return [resource for resource in resources if resource is not None]


def ensure_static(package: Package, resource: str, tree: Any) -> None:
    scan = ReferenceScan(package, reject_external=True)
    scan.xml(resource, tree)
    if scan.issues:
        raise EPUBError(
            "INCOMPLETE_REFERENCES",
            "Unsafe or unresolved export markup",
            {"issues": scan.issues},
        )
    if tree.xpath("//processing-instruction()"):
        raise EPUBError(
            "UNSUPPORTED_TARGET", "Processing instructions cannot be exported"
        )


def as_html(tree: Any) -> bytes:
    for node in tree.iter():
        if not isinstance(node.tag, str):
            continue
        if not node.tag.startswith(XHTML):
            raise EPUBError(
                "UNSUPPORTED_TARGET",
                "HTML export currently supports XHTML elements only",
            )
        node.tag = node.tag[len(XHTML) :]
        language = node.attrib.pop(XML_LANG, None)
        if language is not None:
            if node.get("lang", language) != language:
                raise EPUBError("INVALID_XHTML", "Conflicting language declarations")
            node.set("lang", language)
        semantics = node.attrib.pop(EPUB_TYPE, None)
        if semantics is not None:
            if node.get("data-epub-type") is not None:
                raise EPUBError("INVALID_XHTML", "Conflicting EPUB semantic attribute")
            node.set("data-epub-type", semantics)
        if any(key.startswith("{") for key in node.attrib):
            raise EPUBError("UNSUPPORTED_TARGET", "Unknown namespaced HTML attribute")
    etree.cleanup_namespaces(tree)
    return etree.tostring(
        tree.getroot(), method="html", encoding="UTF-8", doctype="<!DOCTYPE html>"
    )


def write_document_export(
    archive: ZipFile, package: Package, request: ExportRequest, candidate: Path
) -> list[str]:
    resources = select_resources(package, request)
    total = sum(archive.getinfo(resource).file_size for resource in resources)
    if total > MAX_EXPORT_BYTES:
        raise EPUBError(
            "RESOURCE_LIMIT", "Selected export content exceeds byte limit"
        )
    with candidate.open("wb") as target:
        if request.format == "json":
            target.write(b'{"chapters":[')
        for index, resource in enumerate(resources):
            data = read_xml(archive, resource)
            tree = parse_document(data)
            if request.format == "txt":
                if index:
                    target.write(b"\n\n")
                target.write(plain_text(tree).encode("utf-8"))
            else:
                ensure_static(package, resource, tree)
                if request.format == "xhtml":
                    target.write(data)
                elif request.format == "html":
                    target.write(as_html(tree))
                else:
                    if index:
                        target.write(b",")
                    target.write(
                        json.dumps(
                            {
                                "resource": resource,
                                "text": plain_text(tree),
                                "xhtml": etree.tostring(
                                    tree, encoding="unicode"
                                ),
                            },
                            ensure_ascii=False,
                        ).encode("utf-8")
                    )
            if target.tell() > MAX_EXPORT_BYTES:
                raise EPUBError(
                    "RESOURCE_LIMIT", "Export exceeds byte limit"
                )
        if request.format == "json":
            target.write(b"]}")
            if target.tell() > MAX_EXPORT_BYTES:
                raise EPUBError(
                    "RESOURCE_LIMIT", "JSON export exceeds byte limit"
                )
        target.flush()
        os.fsync(target.fileno())
    return resources


def write_bundle(archive: ZipFile, package: Package, candidate: Path) -> list[str]:
    entries = [info for info in archive.infolist() if not info.is_dir()]
    if sum(info.file_size for info in entries) > MAX_EXPORT_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Export bundle exceeds byte limit")
    resources = [info.filename for info in entries]
    if len({name.casefold() for name in resources}) != len(resources):
        raise EPUBError("UNSAFE_PATH", "Bundle has case-insensitive path collisions")
    with ZipFile(candidate, "w", compression=ZIP_DEFLATED) as output:
        for info in entries:
            with (
                archive.open(info) as source,
                output.open("publication/" + info.filename, "w") as target,
            ):
                copyfileobj(source, target, length=1024 * 1024)
        index = json.dumps(
            {
                "package": package.path,
                "spine": [entry.model_dump() for entry in package.reading_order()],
                "resources": resources,
            },
            ensure_ascii=False,
        ).encode("utf-8")
        if len(index) > MAX_EXPORT_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Export bundle index exceeds limit")
        output.writestr("manifest.json", index)
    with candidate.open("rb") as stream:
        os.fsync(stream.fileno())
    return resources


def export(request: ExportRequest) -> ExportResult:
    suffix = ".zip" if request.format == "bundle" else "." + request.format
    output = output_path(request.output, suffix=suffix)
    source = Path(request.source).absolute()
    losses = [
        "Linked images, fonts, stylesheets and other assets are not copied or rebased."
    ]
    if request.format == "bundle":
        if request.resource is not None:
            raise EPUBError("INVALID_TARGET", "Bundle export includes the whole book")
        losses = [
            "ZIP member metadata and explicit directory entries are not retained."
        ]
    elif request.format == "txt":
        losses = [
            "Only editable body text and block breaks are exported; markup, layout, metadata, links and non-text content are omitted."
        ]
    elif request.format == "json":
        losses.append(
            "Exports selected XHTML and text; not a lossless EPUB reconstruction format."
        )
    elif request.format == "html":
        losses.append(
            "XHTML is serialized as HTML; EPUB type becomes data-epub-type and XML language becomes lang."
        )
    with TemporaryDirectory(dir=output.parent, prefix=".epubkit-export-") as temporary:
        candidate = Path(temporary) / "export"
        with open_regular(source) as stream:
            if digest(stream) != request.source_sha256:
                raise EPUBError("STALE_SOURCE", "Source digest differs")
            with ZipFile(stream) as archive:
                check_archive(archive)
                package = Package(archive)
                if package.version != "3.0" or package.protected:
                    raise EPUBError(
                        "UNSUPPORTED_TARGET",
                        "Export requires an unprotected EPUB 3 publication",
                    )
                if request.format == "bundle":
                    resources = write_bundle(archive, package, candidate)
                else:
                    resources = write_document_export(
                        archive, package, request, candidate
                    )
        if path_digest(source) != request.source_sha256:
            raise EPUBError("STALE_SOURCE", "Source changed during export")
        checksum = path_digest(candidate)
        try:
            os.link(candidate, output, follow_symlinks=False)
        except FileExistsError as exc:
            raise EPUBError("OUTPUT_CONFLICT", "Export output already exists") from exc
        result = ExportResult(
            path=str(output),
            format=request.format,
            source_sha256=request.source_sha256,
            output_sha256=checksum,
            resources=resources,
            losses=losses,
        )
        try:
            sync_directory(output.parent)
        except OSError as exc:
            result.durability_issue = str(exc)
        return result
