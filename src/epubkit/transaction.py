import os
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from zipfile import ZipFile

from epubkit.book.archive import check_archive, digest, open_regular, path_digest, write_candidate
from epubkit.book.package import Package
from epubkit.models import (
    AssetEdit,
    ChapterAdd,
    ChapterMerge,
    ChapterRemove,
    ChapterSplit,
    CoverReplace,
    DeclarationEdit,
    EditRequest,
    EditResult,
    EPUBError,
    FontEmbed,
    FontReplace,
    FontSubset,
    MetadataAdd,
    MetadataRemove,
    NavigationRename,
    NodeEdit,
    ResourceRemove,
    ResourceRename,
    RuleEdit,
    SpineReorder,
    StyleReplace,
    TextReplace,
)
from epubkit.tools.content import ContentEdits
from epubkit.validation import validate

if TYPE_CHECKING:
    from epubkit.tools.styles import StyleEdits


def output_path(value: str) -> Path:
    raw = Path(value).absolute()
    if not raw.parent.is_dir():
        raise EPUBError("INVALID_OUTPUT", "Output directory does not exist")
    output = raw.parent.resolve(strict=True) / raw.name
    if output.exists() or output.is_symlink():
        raise EPUBError("OUTPUT_CONFLICT", "Output must be a new file")
    if output.suffix.lower() != ".epub":
        raise EPUBError("INVALID_OUTPUT", "Output must have an .epub extension")

    return output


def validate_and_publish(
    candidate: Path, output: Path, verify_inputs: Callable[[], None],
    expected_digest: str | None = None,
) -> dict[str, object]:
    candidate_digest = path_digest(candidate)
    if expected_digest is not None and candidate_digest != expected_digest:
        raise EPUBError("STALE_CANDIDATE", "Candidate digest differs from approved preview")
    accepted, report = validate(candidate)
    if not accepted:
        raise EPUBError("VALIDATION_FAILED", "Candidate did not pass EPUBCheck", report)
    if path_digest(candidate) != candidate_digest:
        raise EPUBError("STALE_CANDIDATE", "Candidate changed during validation")
    verify_inputs()
    if path_digest(candidate) != candidate_digest:
        raise EPUBError("STALE_CANDIDATE", "Candidate changed before publication")
    with candidate.open("rb") as candidate_stream:
        os.fsync(candidate_stream.fileno())
    try:
        os.link(candidate, output)
    except FileExistsError as exc:
        raise EPUBError("OUTPUT_CONFLICT", "Output already exists") from exc
    return report


def execute(request: EditRequest, *, prepare: bool = False) -> EditResult:
    source = Path(request.source).resolve(strict=True)
    output = output_path(request.output)

    inputs: list[tuple[Path, str]] = []

    def verify_source() -> None:
        if path_digest(source) != request.source_sha256:
            raise EPUBError("STALE_SOURCE", "Source changed during execution")
        for path, expected in inputs:
            if path_digest(path) != expected:
                raise EPUBError("STALE_SOURCE", "Chapter input changed during execution")

    with open_regular(source) as stream:
        if digest(stream) != request.source_sha256:
            raise EPUBError("STALE_SOURCE", "Source SHA-256 differs from request")
        with ZipFile(stream) as archive:
            check_archive(archive)
            package = Package(archive)
            if package.protected:
                raise EPUBError("PROTECTED_BOOK", "Signed or encrypted book is not editable yet")
            changes = []
            overlay: dict[str, bytes] = {}
            content: ContentEdits | None = None
            renames: dict[str, str] = {}
            additions: dict[str, bytes] = {}
            deletions: set[str] = set()
            structural = False
            styles: StyleEdits | None = None
            for operation in request.operations:
                if isinstance(operation, MetadataAdd):
                    change = package.add(operation)
                elif isinstance(operation, MetadataRemove):
                    change = package.remove(operation)
                elif isinstance(operation, CoverReplace):
                    from epubkit.tools.images import replace_cover

                    change = replace_cover(package, overlay, operation)
                    inputs.append((Path(operation.image).absolute(), operation.image_sha256))
                elif isinstance(operation, (ChapterAdd, ChapterRemove, ChapterSplit, ChapterMerge)):
                    from epubkit.tools.chapters import (
                        add_chapter,
                        merge_chapters,
                        remove_chapter,
                        split_chapter,
                    )

                    if len(request.operations) != 1:
                        raise EPUBError("UNSUPPORTED_BATCH", "Chapter structure edit requires its own transaction")
                    structural = True
                    if isinstance(operation, ChapterAdd):
                        change = add_chapter(package, operation, overlay, additions, inputs)
                    elif isinstance(operation, ChapterSplit):
                        change = split_chapter(package, operation, overlay, additions)
                    elif isinstance(operation, ChapterMerge):
                        change = merge_chapters(package, operation, overlay, deletions)
                    else:
                        change = remove_chapter(package, operation, overlay, deletions)
                elif isinstance(operation, AssetEdit):
                    from epubkit.tools.assets import edit_asset

                    if len(request.operations) != 1:
                        raise EPUBError("UNSUPPORTED_BATCH", "Asset edit requires its own transaction")
                    structural = True
                    change = edit_asset(package, operation, overlay, additions, deletions, inputs)
                elif isinstance(operation, ResourceRemove):
                    from epubkit.tools.resources import remove_unused

                    if len(request.operations) != 1:
                        raise EPUBError("UNSUPPORTED_BATCH", "Unused resource removal requires its own transaction")
                    structural = True
                    change = remove_unused(package, operation, deletions)
                elif isinstance(operation, ResourceRename):
                    from epubkit.tools.resources import rename_resource

                    if len(request.operations) != 1:
                        raise EPUBError("UNSUPPORTED_BATCH", "Resource rename currently requires its own transaction")
                    change = rename_resource(package, operation, overlay, renames)
                elif isinstance(operation, (FontEmbed, FontReplace)):
                    from epubkit.tools.fonts import embed_font, replace_font

                    if len(request.operations) != 1:
                        raise EPUBError("UNSUPPORTED_BATCH", "Font embedding or replacement requires its own transaction")
                    if isinstance(operation, FontEmbed):
                        change = embed_font(package, operation, overlay, additions)
                    else:
                        change = replace_font(package, operation, overlay)
                    inputs.append((Path(operation.font).absolute(), operation.font_sha256))
                elif isinstance(operation, FontSubset):
                    from epubkit.tools.fonts import subset_font

                    if len(request.operations) != 1:
                        raise EPUBError("UNSUPPORTED_BATCH", "Font subset currently requires its own transaction")
                    change = subset_font(package, operation, overlay)
                elif isinstance(operation, (StyleReplace, RuleEdit, DeclarationEdit)):
                    if styles is None:
                        from epubkit.tools.styles import StyleEdits

                        styles = StyleEdits(package)
                    change = styles.replace(operation)
                    if isinstance(operation, (RuleEdit, DeclarationEdit)):
                        structural = True
                elif isinstance(operation, SpineReorder):
                    change = package.reorder(operation)
                elif isinstance(operation, (TextReplace, NavigationRename, NodeEdit)):
                    if content is None:
                        content = ContentEdits(package)
                    if isinstance(operation, NavigationRename):
                        from epubkit.tools.navigation import rename

                        change = rename(content, operation)
                    elif isinstance(operation, NodeEdit):
                        structural = True
                        change = content.edit_node(operation)
                    else:
                        change = content.replace(operation)
                else:
                    change = package.replace(operation)
                if change is not None:
                    changes.append(change)
            if not changes:
                verify_source()
                return EditResult(
                    path=str(source), version=package.version,
                    changed=False, changes=[], validated=False,
                )

            if content is not None:
                content.flush(overlay)
            if styles is not None:
                styles.flush(overlay)
            if package.dirty or package.version == "3.0":
                data, modified = package.serialize_changed()
                overlay[package.path] = data
                if modified is not None:
                    changes.append(modified)
            with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
                candidate = Path(temporary) / "candidate.epub"
                write_candidate(archive, candidate, overlay, renames, additions, deletions)
                with ZipFile(candidate) as changed_archive:
                    check_archive(changed_archive)
                    if structural:
                        from epubkit.tools.chapters import check_references

                        check_references(Package(changed_archive))
                result = EditResult(
                    path=str(output), version=package.version, changed=True,
                    changes=changes, validated=False,
                )
                if prepare:
                    from epubkit.preview import store_preview

                    verify_source()
                    return store_preview(candidate, result, request, [(source, request.source_sha256), *inputs])
                result.validation = validate_and_publish(candidate, output, verify_source)
                result.validated = True
                return result
