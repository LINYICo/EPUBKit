import os
import stat
from collections.abc import Callable
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from zipfile import ZipFile

from epubkit.book.archive import (
    ArchiveView,
    check_archive,
    digest,
    open_regular,
    path_digest,
)
from epubkit.book.package import Package
from epubkit.models import (
    AnchorRename,
    AssetEdit,
    AttributeEdit,
    Change,
    ChapterAdd,
    ChapterMerge,
    ChapterRemove,
    ChapterSplit,
    CoverReplace,
    CoverSet,
    DeclarationEdit,
    EditRequest,
    EditResult,
    EPUBError,
    FontConvert,
    FontDeobfuscate,
    FontEmbed,
    FontInstantiate,
    FontReplace,
    FontSubset,
    IdentifierReplace,
    ImageTransform,
    InlineDeclarationEdit,
    MetadataAdd,
    MetadataNodeEdit,
    MetadataRemove,
    NavigationRename,
    NodeEdit,
    NodeMoveBetween,
    NodeTransfer,
    ResourceRemove,
    ResourceRename,
    RuleEdit,
    SpineReorder,
    StyleCopyBetween,
    StyleReplace,
    TextRangeReplace,
    TextReplace,
)
from epubkit.tools.content import ContentEdits
from epubkit.validation import compare_existing_errors, validate

if TYPE_CHECKING:
    from epubkit.tools.styles import StyleEdits


def output_path(
    value: str, overwrite_sha256: str | None = None, *, suffix: str = ".epub"
) -> Path:
    raw = Path(value).absolute()
    if not raw.parent.is_dir():
        raise EPUBError("INVALID_OUTPUT", "Output directory does not exist")
    output = raw.parent.resolve(strict=True) / raw.name
    if output.is_symlink() or (overwrite_sha256 is None and output.exists()):
        raise EPUBError(
            "OUTPUT_CONFLICT",
            "Output must be a new file or explicitly authorized regular file",
        )
    if overwrite_sha256 is not None and (
        not output.is_file() or path_digest(output) != overwrite_sha256
    ):
        raise EPUBError("STALE_OUTPUT", "Authorized output digest differs")
    if output.suffix.lower() != suffix:
        raise EPUBError("INVALID_OUTPUT", f"Output must have a {suffix} extension")

    return output


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def validate_and_publish(
    candidate: Path,
    output: Path,
    verify_inputs: Callable[[], None],
    expected_digest: str | None = None,
    *,
    overwrite_sha256: str | None = None,
    baseline_source: Path | None = None,
) -> dict[str, object]:
    candidate_digest = path_digest(candidate)
    if expected_digest is not None and candidate_digest != expected_digest:
        raise EPUBError(
            "STALE_CANDIDATE", "Candidate digest differs from approved preview"
        )
    accepted, report = validate(candidate)
    if not accepted:
        if baseline_source is None:
            raise EPUBError(
                "VALIDATION_FAILED", "Candidate did not pass EPUBCheck", report
            )
        verify_inputs()
        baseline_accepted, baseline = validate(baseline_source)
        if baseline_accepted:
            raise EPUBError(
                "VALIDATION_FAILED", "Candidate introduced validation errors", report
            )
        report = compare_existing_errors(baseline_source, candidate, baseline, report)
    verify_inputs()
    directory_fd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        candidate_fd = os.open(
            candidate.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
    except BaseException:
        os.close(directory_fd)
        raise
    try:
        with open_regular(candidate) as candidate_stream:
            if digest(candidate_stream) != candidate_digest:
                raise EPUBError(
                    "STALE_CANDIDATE", "Candidate changed before publication"
                )
            os.fsync(candidate_stream.fileno())
            info = os.fstat(candidate_stream.fileno())
            current = os.stat(
                candidate.name, dir_fd=candidate_fd, follow_symlinks=False
            )
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise EPUBError("STALE_CANDIDATE", "Candidate identity changed")
            if overwrite_sha256 is None:
                try:
                    os.link(
                        candidate.name,
                        output.name,
                        src_dir_fd=candidate_fd,
                        dst_dir_fd=directory_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError as exc:
                    raise EPUBError("OUTPUT_CONFLICT", "Output already exists") from exc
            else:
                fd = os.open(
                    output.name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=directory_fd,
                )
                with os.fdopen(fd, "rb") as destination:
                    original = os.fstat(destination.fileno())
                    if not stat.S_ISREG(original.st_mode):
                        raise EPUBError(
                            "STALE_OUTPUT", "Authorized output is not regular"
                        )
                    try:
                        flock(destination.fileno(), LOCK_EX | LOCK_NB)
                    except BlockingIOError as exc:
                        raise EPUBError(
                            "OUTPUT_BUSY", "Authorized output is locked"
                        ) from exc
                    if digest(destination) != overwrite_sha256:
                        raise EPUBError(
                            "STALE_OUTPUT", "Authorized output digest differs"
                        )
                    actual = os.stat(
                        output.name, dir_fd=directory_fd, follow_symlinks=False
                    )
                    if (original.st_dev, original.st_ino) != (
                        actual.st_dev,
                        actual.st_ino,
                    ):
                        raise EPUBError(
                            "STALE_OUTPUT", "Authorized output identity changed"
                        )
                    os.replace(
                        candidate.name,
                        output.name,
                        src_dir_fd=candidate_fd,
                        dst_dir_fd=directory_fd,
                    )
            try:
                os.fsync(directory_fd)
            except OSError as exc:
                report["durability_issue"] = (
                    f"Published, but destination directory sync failed: {exc}"
                )
    finally:
        os.close(candidate_fd)
        os.close(directory_fd)
    report["output_sha256"] = candidate_digest
    return report


def execute(request: EditRequest, *, prepare: bool = False) -> EditResult:
    source = Path(request.source).absolute()
    overwrite_sha256 = request.source_sha256 if request.overwrite_source else None
    if request.overwrite_source and (
        source.is_symlink() or source.resolve() != Path(request.output).resolve()
    ):
        raise EPUBError(
            "INVALID_OUTPUT",
            "Overwrite authorization is restricted to the original source path",
        )
    output = output_path(request.output, overwrite_sha256)

    inputs: list[tuple[Path, str]] = []

    def verify_source() -> None:
        if path_digest(source) != request.source_sha256:
            raise EPUBError("STALE_SOURCE", "Source changed during execution")
        for path, expected in dict.fromkeys(inputs):
            if path_digest(path) != expected:
                raise EPUBError(
                    "STALE_SOURCE", "Chapter input changed during execution"
                )

    with open_regular(source) as stream:
        if digest(stream) != request.source_sha256:
            raise EPUBError("STALE_SOURCE", "Source SHA-256 differs from request")
        with ZipFile(stream) as archive:
            container_issue = check_archive(archive, repairable=request.repair_mimetype)
            view = ArchiveView(archive)
            package = Package(view)
            if package.protected and not (
                request.operations
                and isinstance(request.operations[0], FontDeobfuscate)
            ):
                raise EPUBError(
                    "PROTECTED_BOOK", "Signed or encrypted book is not editable yet"
                )
            upgrading = package.version == "2.0"
            if (
                upgrading or container_issue is not None
            ) and request.allow_existing_errors:
                raise EPUBError(
                    "UPGRADE_REQUIRED_REPAIR",
                    "Migration or container repair requires strict EPUB 3.3 validation",
                )
            changes: list[Change] = []
            if container_issue is not None:
                changes.append(
                    Change(
                        field="container.mimetype",
                        before=container_issue,
                        after="Canonical stored first member",
                    )
                )
            overlay: dict[str, bytes] = {}
            content: ContentEdits | None = None
            renames: dict[str, str] = {}
            additions: dict[str, bytes] = {}
            deletions: set[str] = set()
            structural = False
            styles: StyleEdits | None = None

            def flush() -> None:
                nonlocal content, styles
                if content is not None:
                    content.flush(overlay)
                    content = None
                if styles is not None:
                    styles.flush(overlay)
                    styles = None
                view.apply(overlay, renames, additions, deletions)
                overlay.clear()
                renames.clear()
                additions.clear()
                deletions.clear()

            for index, operation in enumerate(request.operations):
                resource_operation = isinstance(
                    operation,
                    (
                        CoverReplace,
                        CoverSet,
                        ChapterAdd,
                        ChapterRemove,
                        ChapterSplit,
                        ChapterMerge,
                        AssetEdit,
                        ResourceRemove,
                        ResourceRename,
                        AnchorRename,
                        NodeMoveBetween,
                        StyleCopyBetween,
                        FontDeobfuscate,
                        FontConvert,
                        FontInstantiate,
                        ImageTransform,
                        FontEmbed,
                        FontReplace,
                        FontSubset,
                    ),
                )
                if resource_operation:
                    flush()
                if isinstance(operation, FontDeobfuscate):
                    from epubkit.tools.fonts import remove_obfuscation

                    if index != 0 or request.allow_existing_errors:
                        raise EPUBError(
                            "PROTECTED_BOOK",
                            "Obfuscation removal must be first and strictly validated",
                        )
                    changes.extend(
                        remove_obfuscation(package, operation, overlay, deletions)
                    )
                    flush()
                    package.protected = False
                    structural = True
                    continue
                if isinstance(operation, MetadataAdd):
                    change = package.add(operation)
                elif isinstance(operation, MetadataRemove):
                    change = package.remove(operation)
                elif isinstance(operation, MetadataNodeEdit):
                    from epubkit.tools.metadata import edit_metadata

                    change = edit_metadata(package, operation)
                elif isinstance(operation, IdentifierReplace):
                    from epubkit.tools.metadata import replace_identifier

                    if content is None:
                        content = ContentEdits(package)
                    assert content is not None
                    change = replace_identifier(content, operation)
                elif isinstance(operation, CoverSet):
                    from epubkit.tools.images import set_cover

                    change = set_cover(package, operation)
                elif isinstance(operation, CoverReplace):
                    from epubkit.tools.images import replace_cover

                    change = replace_cover(package, overlay, operation)
                    inputs.append(
                        (Path(operation.image).absolute(), operation.image_sha256)
                    )
                elif isinstance(
                    operation, (ChapterAdd, ChapterRemove, ChapterSplit, ChapterMerge)
                ):
                    from epubkit.tools.chapters import (
                        add_chapter,
                        merge_chapters,
                        remove_chapter,
                        split_chapter,
                    )

                    structural = True
                    if isinstance(operation, ChapterAdd):
                        change = add_chapter(
                            package, operation, overlay, additions, inputs
                        )
                    elif isinstance(operation, ChapterSplit):
                        change = split_chapter(package, operation, overlay, additions)
                    elif isinstance(operation, ChapterMerge):
                        change = merge_chapters(package, operation, overlay, deletions)
                    else:
                        change = remove_chapter(package, operation, overlay, deletions)
                elif isinstance(operation, AssetEdit):
                    from epubkit.tools.assets import edit_asset

                    structural = True
                    change = edit_asset(
                        package, operation, overlay, additions, deletions, inputs
                    )
                elif isinstance(operation, ResourceRemove):
                    from epubkit.tools.resources import remove_unused

                    structural = True
                    change = remove_unused(package, operation, deletions)
                elif isinstance(operation, AnchorRename):
                    from epubkit.tools.resources import rename_anchor

                    structural = True
                    change = rename_anchor(package, operation, overlay)
                elif isinstance(operation, NodeMoveBetween):
                    from epubkit.tools.content import move_between

                    structural = True
                    change = move_between(package, operation, overlay)
                elif isinstance(operation, StyleCopyBetween):
                    from epubkit.tools.styles import copy_style_between

                    structural = True
                    change = copy_style_between(package, operation, overlay)
                elif isinstance(operation, ResourceRename):
                    from epubkit.tools.resources import rename_resource

                    structural = True
                    change = rename_resource(package, operation, overlay, renames)
                elif isinstance(operation, (FontEmbed, FontReplace)):
                    from epubkit.tools.fonts import embed_font, replace_font

                    if isinstance(operation, FontEmbed):
                        change = embed_font(package, operation, overlay, additions)
                    else:
                        change = replace_font(package, operation, overlay)
                    inputs.append(
                        (Path(operation.font).absolute(), operation.font_sha256)
                    )
                elif isinstance(operation, FontConvert):
                    from epubkit.tools.fonts import convert_embedded_font

                    structural = True
                    change = convert_embedded_font(
                        package, operation, additions, overlay
                    )
                elif isinstance(operation, FontInstantiate):
                    from epubkit.tools.fonts import instantiate_embedded_font

                    structural = True
                    change = instantiate_embedded_font(package, operation, additions)
                elif isinstance(operation, ImageTransform):
                    from epubkit.tools.images import transform_image

                    structural = True
                    change = transform_image(package, operation, additions)
                elif isinstance(operation, FontSubset):
                    from epubkit.tools.fonts import subset_font

                    structural = structural or operation.synchronize_unicode_range
                    change = subset_font(package, operation, overlay)
                elif (
                    isinstance(operation, (RuleEdit, DeclarationEdit))
                    and operation.path is not None
                ):
                    from epubkit.tools.styles import edit_embedded

                    if content is None:
                        content = ContentEdits(package)
                    assert content is not None
                    structural = True
                    change = edit_embedded(content, operation)
                elif isinstance(operation, (StyleReplace, RuleEdit, DeclarationEdit)):
                    if styles is None:
                        from epubkit.tools.styles import StyleEdits

                        styles = StyleEdits(package)
                    assert styles is not None
                    change = styles.replace(operation)
                    if isinstance(operation, (RuleEdit, DeclarationEdit)):
                        structural = True
                elif isinstance(operation, SpineReorder):
                    change = package.reorder(operation)
                elif isinstance(
                    operation,
                    (
                        TextReplace,
                        TextRangeReplace,
                        NavigationRename,
                        NodeEdit,
                        NodeTransfer,
                        AttributeEdit,
                        InlineDeclarationEdit,
                    ),
                ):
                    if content is None:
                        content = ContentEdits(package)
                    assert content is not None
                    if isinstance(operation, NavigationRename):
                        from epubkit.tools.navigation import rename

                        change = rename(content, operation)
                    elif isinstance(operation, InlineDeclarationEdit):
                        from epubkit.tools.styles import edit_inline

                        structural = True
                        change = edit_inline(content, operation)
                    elif isinstance(operation, AttributeEdit):
                        structural = True
                        change = content.edit_attribute(operation)
                    elif isinstance(operation, NodeTransfer):
                        structural = True
                        change = content.transfer(operation)
                    elif isinstance(operation, NodeEdit):
                        structural = True
                        change = content.edit_node(operation)
                    elif isinstance(operation, TextRangeReplace):
                        change = content.replace_range(operation)
                    else:
                        change = content.replace(operation)
                else:
                    change = package.replace(operation)
                if change is not None:
                    changes.append(change)
                if resource_operation:
                    flush()
            if upgrading:
                from epubkit.tools.upgrade import upgrade

                flush()
                changes.extend(upgrade(package, additions, overlay))
                flush()
            if not changes:
                verify_source()
                return EditResult(
                    path=str(source),
                    version=package.version,
                    changed=False,
                    changes=[],
                    validated=False,
                )

            flush()
            if package.dirty or package.version == "3.0":
                data, modified = package.serialize_changed()
                overlay[package.path] = data
                if modified is not None:
                    changes.append(modified)
            with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
                candidate = Path(temporary) / "candidate.epub"
                view.apply(overlay, renames, additions, deletions)
                view.write(candidate)
                with ZipFile(candidate) as changed_archive:
                    check_archive(changed_archive)
                    if structural:
                        from epubkit.tools.chapters import check_references

                        check_references(Package(changed_archive))
                result = EditResult(
                    path=str(output),
                    version=package.version,
                    changed=True,
                    changes=changes,
                    validated=False,
                )
                if prepare:
                    from epubkit.preview import store_preview

                    verify_source()
                    return store_preview(
                        candidate,
                        result,
                        request,
                        [(source, request.source_sha256), *inputs],
                    )
                result.validation = validate_and_publish(
                    candidate,
                    output,
                    verify_source,
                    overwrite_sha256=overwrite_sha256,
                    baseline_source=source if request.allow_existing_errors else None,
                )
                result.validated = not bool(
                    result.validation.get("baseline_errors_preserved")
                )
                result.published = True
                result.output_sha256 = str(result.validation["output_sha256"])
                return result
