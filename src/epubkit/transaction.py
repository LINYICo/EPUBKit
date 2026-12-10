from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from zipfile import ZipFile

from epubkit.book.archive import (
    ArchiveView,
    check_archive,
    digest,
    open_regular,
    require_source_digest,
    verify_input_digests,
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
    FontReplace,
    FontSubset,
    IdentifierReplace,
    ImageTransform,
    InlineDeclarationEdit,
    MetadataAdd,
    MetadataNodeEdit,
    MetadataRemove,
    NavigationRename,
    NavigationTreeEdit,
    NodeEdit,
    NodeMoveBetween,
    NodeTransfer,
    PackageAttribute,
    ResourceRemove,
    ResourceRename,
    RuleEdit,
    SpineItemEdit,
    SpineReorder,
    StyleCopyBetween,
    StyleReplace,
    TextLocation,
    TextRangeReplace,
    TextReplace,
)
from epubkit.models.base import ConditionalOperation, operation_error
from epubkit.models.query import QueryOptions
from epubkit.publication.atomic import mark_published, output_path, validate_and_publish
from epubkit.tools.content.document import ContentEdits

if TYPE_CHECKING:
    from epubkit.tools.css.styles import StyleEdits


def execute(
    request: EditRequest,
    *,
    prepare: bool = False,
    staged_queries: list[QueryOptions] | None = None,
) -> EditResult:
    if staged_queries and (not prepare or len(staged_queries) > 20):
        raise EPUBError("INVALID_QUERY", "Staged queries require an edit preview")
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
        verify_input_digests(
            [(source, request.source_sha256)], "Source changed during execution"
        )
        verify_input_digests(inputs, "Chapter input changed during execution")

    with open_regular(source) as stream:
        require_source_digest(
            request.source_sha256, digest(stream), "Source SHA-256 differs from request"
        )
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
            if upgrading and staged_queries:
                raise EPUBError("INVALID_QUERY", "Migrate before staged queries")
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
            styles: StyleEdits | None = None

            def document_edits() -> ContentEdits:
                nonlocal content
                if content is None:
                    content = ContentEdits(package)
                return content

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

            structural = False
            text_digests: dict[int, tuple[TextLocation, str]] | None = (
                {}
                if any(
                    isinstance(item, TextReplace)
                    and not isinstance(item.slot_sha256, str)
                    for item in request.operations
                )
                else None
            )
            for index, operation in enumerate(request.operations):
                try:
                    if isinstance(operation, ConditionalOperation):
                        operation.check_fields()
                    if text_digests is not None and not isinstance(
                        operation, TextReplace
                    ):
                        text_digests.clear()
                    structural_resource = isinstance(
                        operation,
                        (
                            FontDeobfuscate,
                            ChapterAdd,
                            ChapterRemove,
                            ChapterSplit,
                            ChapterMerge,
                            AssetEdit,
                            ResourceRemove,
                            AnchorRename,
                            NodeMoveBetween,
                            StyleCopyBetween,
                            ResourceRename,
                            FontConvert,
                            ImageTransform,
                        ),
                    )
                    resource_operation = structural_resource or isinstance(
                        operation,
                        (CoverReplace, CoverSet, FontEmbed, FontReplace, FontSubset),
                    )
                    structural = (
                        structural
                        or structural_resource
                        or isinstance(
                            operation,
                            (
                                RuleEdit,
                                InlineDeclarationEdit,
                                AttributeEdit,
                                NodeTransfer,
                                NodeEdit,
                                NavigationTreeEdit,
                            ),
                        )
                        or (
                            isinstance(operation, DeclarationEdit)
                            and operation.path is not None
                        )
                        or (
                            isinstance(operation, CoverReplace)
                            and operation.destination is not None
                        )
                        or (
                            isinstance(operation, FontSubset)
                            and operation.synchronize_unicode_range
                        )
                    )
                    if resource_operation:
                        flush()
                    if isinstance(operation, FontDeobfuscate):
                        from epubkit.tools.fonts.core import remove_obfuscation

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

                        change = replace_identifier(document_edits(), operation)
                    elif isinstance(operation, CoverSet):
                        from epubkit.tools.resources.images import set_cover

                        change = set_cover(package, operation)
                    elif isinstance(operation, CoverReplace):
                        from epubkit.tools.resources.images import replace_cover

                        change = replace_cover(package, overlay, operation, additions)
                        inputs.append(
                            (Path(operation.image).absolute(), operation.image_sha256)
                        )
                    elif isinstance(
                        operation,
                        (ChapterAdd, ChapterRemove, ChapterSplit, ChapterMerge),
                    ):
                        from epubkit.tools.content.chapters import (
                            add_chapter,
                            merge_chapters,
                            remove_chapter,
                            split_chapter,
                        )

                        if isinstance(operation, ChapterAdd):
                            change = add_chapter(
                                package, operation, overlay, additions, inputs
                            )
                        elif isinstance(operation, ChapterSplit):
                            change = split_chapter(
                                package, operation, overlay, additions
                            )
                        elif isinstance(operation, ChapterMerge):
                            change = merge_chapters(
                                package, operation, overlay, deletions
                            )
                        else:
                            change = remove_chapter(
                                package, operation, overlay, deletions
                            )
                    elif isinstance(operation, AssetEdit):
                        from epubkit.tools.resources.assets import edit_asset

                        change = edit_asset(
                            package, operation, overlay, additions, deletions, inputs
                        )
                    elif isinstance(operation, ResourceRemove):
                        from epubkit.tools.resources.references import remove_unused

                        change = remove_unused(package, operation, deletions)
                    elif isinstance(operation, AnchorRename):
                        from epubkit.tools.resources.references import rename_anchor

                        change = rename_anchor(package, operation, overlay)
                    elif isinstance(operation, NodeMoveBetween):
                        from epubkit.tools.content.chapters import move_between

                        change = move_between(package, operation, overlay)
                    elif isinstance(operation, StyleCopyBetween):
                        from epubkit.tools.css.styles import copy_style_between

                        change = copy_style_between(package, operation, overlay)
                    elif isinstance(operation, ResourceRename):
                        from epubkit.tools.resources.references import rename_resource

                        change = rename_resource(package, operation, overlay, renames)
                    elif isinstance(operation, (FontEmbed, FontReplace)):
                        from epubkit.tools.fonts.core import embed_font, replace_font

                        if isinstance(operation, FontEmbed):
                            change = embed_font(package, operation, overlay, additions)
                        else:
                            change = replace_font(package, operation, overlay)
                        inputs.append(
                            (Path(operation.font).absolute(), operation.font_sha256)
                        )
                    elif isinstance(operation, FontConvert):
                        from epubkit.tools.fonts.core import convert_embedded_font

                        change = convert_embedded_font(
                            package, operation, additions, overlay
                        )
                    elif isinstance(operation, ImageTransform):
                        from epubkit.tools.resources.images import transform_image

                        change = transform_image(package, operation, additions)
                    elif isinstance(operation, FontSubset):
                        from epubkit.tools.fonts.core import subset_font

                        change = subset_font(package, operation, overlay)
                    elif (
                        isinstance(operation, (RuleEdit, DeclarationEdit))
                        and operation.path is not None
                    ):
                        from epubkit.tools.css.styles import edit_embedded

                        change = edit_embedded(document_edits(), operation)
                    elif isinstance(
                        operation, (StyleReplace, RuleEdit, DeclarationEdit)
                    ):
                        if styles is None:
                            from epubkit.tools.css.styles import StyleEdits

                            styles = StyleEdits(package)
                        assert styles is not None
                        change = styles.replace(operation)
                        if (
                            isinstance(operation, DeclarationEdit)
                            and not styles.reference_free
                        ):
                            structural = True
                    elif isinstance(operation, (PackageAttribute, SpineItemEdit)):
                        from epubkit.tools.package_edit import edit_package

                        change = edit_package(package, operation)
                    elif isinstance(operation, SpineReorder):
                        change = package.reorder(operation)
                    elif isinstance(
                        operation,
                        (
                            TextReplace,
                            TextRangeReplace,
                            NavigationRename,
                            NavigationTreeEdit,
                            NodeEdit,
                            NodeTransfer,
                            AttributeEdit,
                            InlineDeclarationEdit,
                        ),
                    ):
                        edits = document_edits()
                        if isinstance(operation, NavigationTreeEdit):
                            from epubkit.tools.navigation import edit_tree

                            change = edit_tree(edits, operation)
                        elif isinstance(operation, NavigationRename):
                            from epubkit.tools.navigation import rename

                            change = rename(edits, operation)
                        elif isinstance(operation, InlineDeclarationEdit):
                            from epubkit.tools.css.styles import edit_inline

                            change = edit_inline(edits, operation)
                        elif isinstance(operation, AttributeEdit):
                            change = edits.edit_attribute(operation)
                        elif isinstance(operation, NodeTransfer):
                            change = edits.transfer(operation)
                        elif isinstance(operation, NodeEdit):
                            change = edits.edit_node(operation)
                        elif isinstance(operation, TextRangeReplace):
                            change = edits.replace_range(operation)
                        else:
                            change = edits.replace(operation, text_digests, index)
                    else:
                        change = package.replace(operation)
                    if change is not None:
                        changes.append(change)
                    if resource_operation:
                        flush()
                except EPUBError as exc:
                    operation_error(exc, index, operation)
                    raise
            if upgrading:
                from epubkit.tools.upgrade import upgrade

                flush()
                changes.extend(upgrade(package, additions, overlay))
                flush()
            staged_results = None
            if staged_queries:
                from epubkit.engine import query_many

                flush()
                staged_results = query_many(
                    package, staged_queries, source=request.source
                )
            if not changes:
                verify_source()
                return EditResult(
                    path=str(source),
                    version=package.version,
                    changed=False,
                    changes=[],
                    validated=False,
                    staged_results=staged_results,
                )

            flush()
            if package.dirty or package.version == "3.0":
                data, modified = package.serialize_changed()
                overlay[package.path] = data
                if modified is not None:
                    changes.append(modified)
            flush()
            with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
                candidate = Path(temporary) / "candidate.epub"
                view.write(candidate)
                with ZipFile(candidate) as changed_archive:
                    check_archive(changed_archive)
                    if structural:
                        from epubkit.tools.resources.references import check_references

                        check_references(Package(changed_archive))
                result = EditResult(
                    path=str(output),
                    version=package.version,
                    changed=True,
                    changes=changes,
                    validated=False,
                    staged_results=staged_results,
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
                report = validate_and_publish(
                    candidate,
                    output,
                    verify_source,
                    overwrite_sha256=overwrite_sha256,
                    baseline_source=source if request.allow_existing_errors else None,
                )
                return mark_published(result, report)
