from pathlib import Path
from tempfile import TemporaryDirectory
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
    FontDeobfuscate,
    FontEmbed,
    FontReplace,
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
    ResourceRename,
    RuleEdit,
    SpineItemEdit,
    SpineReorder,
    StyleCopyBetween,
    TextReplace,
)
from epubkit.models.base import ConditionalOperation
from epubkit.models.query import QueryOptions, operation_error
from epubkit.publication.atomic import mark_published, output_path, validate_and_publish
from epubkit.tools.content.document import ContentEdits
from epubkit.tools.content.editing import DocumentOperation, apply_document_edit, text_bindings
lazy from epubkit import engine, preview
lazy from epubkit.tools import metadata, navigation
lazy from epubkit.tools.content import chapters
lazy from epubkit.tools.css import styles as stylesheets
lazy from epubkit.tools.fonts import core as fonts
lazy from epubkit.tools.package_edit import edit_package
lazy from epubkit.tools.resources import images, references
lazy from epubkit.tools.resources.assets import edit_asset
lazy from epubkit.tools.upgrade import upgrade


def execute(
    request: EditRequest, *, prepare: bool = False, staged_queries: list[QueryOptions] | None = None
) -> EditResult:
    if staged_queries and (not prepare or len(staged_queries) > 20):
        raise EPUBError("INVALID_QUERY", "Staged queries require an edit preview")
    source = Path(request.source).absolute()
    overwrite_sha256 = request.source_sha256 if request.overwrite_source else None
    if request.overwrite_source and (
        source.is_symlink() or source.resolve() != Path(request.output).resolve()
    ):
        raise EPUBError(
            "INVALID_OUTPUT", "Overwrite authorization is restricted to the original source path"
        )
    output = output_path(request.output, overwrite_sha256)

    inputs: list[tuple[Path, str]] = []

    def verify_source() -> None:
        verify_input_digests([(source, request.source_sha256)], "Source changed during execution")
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
                request.operations and isinstance(request.operations[0], FontDeobfuscate)
            ):
                raise EPUBError("PROTECTED_BOOK", "Signed or encrypted book is not editable yet")
            upgrading = package.version == "2.0"
            if upgrading and staged_queries:
                raise EPUBError("INVALID_QUERY", "Migrate before staged queries")
            if (upgrading or container_issue is not None) and request.allow_existing_errors:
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
            structural = stage_edits(request, package, view, changes, inputs)
            staged_results = None
            if staged_queries:
                staged_results = engine.query_many(package, staged_queries, source=request.source)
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

            if package.dirty or package.version == "3.0":
                data, modified = package.serialize_changed()
                view.apply({package.path: data}, {}, {}, set())
                if modified is not None:
                    changes.append(modified)
            with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
                candidate = Path(temporary) / "candidate.epub"
                view.write(candidate)
                with ZipFile(candidate) as changed_archive:
                    check_archive(changed_archive)
                    if structural:
                        references.check_references(Package(changed_archive))
                result = EditResult(
                    path=str(output),
                    version=package.version,
                    changed=True,
                    changes=changes,
                    validated=False,
                    staged_results=staged_results,
                )
                if prepare:
                    verify_source()
                    return preview.store_preview(
                        candidate, result, request, [(source, request.source_sha256), *inputs]
                    )
                report = validate_and_publish(
                    candidate,
                    output,
                    verify_source,
                    overwrite_sha256=overwrite_sha256,
                    baseline_source=source if request.allow_existing_errors else None,
                )
                return mark_published(result, report)


StructuralResource = (
    FontDeobfuscate
    | ChapterAdd
    | ChapterRemove
    | ChapterSplit
    | ChapterMerge
    | AssetEdit
    | AnchorRename
    | NodeMoveBetween
    | StyleCopyBetween
    | ResourceRename
    | ImageTransform
)
StructuralDocument = (
    RuleEdit | InlineDeclarationEdit | AttributeEdit | NodeTransfer | NodeEdit | NavigationTreeEdit
)


def stage_edits(
    request: EditRequest,
    package: Package,
    view: ArchiveView,
    changes: list[Change],
    inputs: list[tuple[Path, str]],
) -> bool:
    overlay: dict[str, bytes] = {}
    content: ContentEdits | None = None
    renames: dict[str, str] = {}
    additions: dict[str, bytes] = {}
    deletions: set[str] = set()
    styles: stylesheets.StyleEdits | None = None

    def document_edits() -> ContentEdits:
        nonlocal content
        if content is None:
            content = ContentEdits(package)
        return content

    def flush() -> None:
        nonlocal content, styles
        if content is not None:
            content.flush(overlay, release=True)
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
    text_digests = text_bindings(request.operations)
    for index, operation in enumerate(request.operations):
        try:
            if isinstance(operation, ConditionalOperation):
                operation.check_fields()
            if text_digests is not None and not isinstance(operation, TextReplace):
                text_digests.clear()
            structural_resource = isinstance(operation, StructuralResource)
            resource_operation = structural_resource or isinstance(
                operation, (CoverReplace, CoverSet, FontEmbed, FontReplace)
            )
            structural = (
                structural
                or structural_resource
                or isinstance(operation, StructuralDocument)
                or (isinstance(operation, DeclarationEdit) and operation.path is not None)
                or (isinstance(operation, CoverReplace) and operation.destination is not None)
            )
            if resource_operation:
                flush()
            if isinstance(operation, FontDeobfuscate):
                if index != 0 or request.allow_existing_errors:
                    raise EPUBError(
                        "PROTECTED_BOOK", "Obfuscation removal must be first and strictly validated"
                    )
                changes.extend(fonts.remove_obfuscation(package, operation, overlay, deletions))
                flush()
                package.protected = False
                continue
            if isinstance(operation, MetadataAdd):
                change = package.add(operation)
            elif isinstance(operation, MetadataRemove):
                change = package.remove(operation)
            elif isinstance(operation, MetadataNodeEdit):
                change = metadata.edit_metadata(package, operation)
            elif isinstance(operation, IdentifierReplace):
                change = metadata.replace_identifier(document_edits(), operation)
            elif isinstance(operation, CoverSet):
                change = images.set_cover(package, operation)
            elif isinstance(operation, CoverReplace):
                change = images.replace_cover(package, overlay, operation, additions)
                inputs.append((Path(operation.image).absolute(), operation.image_sha256))
            elif isinstance(operation, ChapterAdd):
                change = chapters.add_chapter(package, operation, overlay, additions, inputs)
            elif isinstance(operation, ChapterSplit):
                change = chapters.split_chapter(package, operation, overlay, additions)
            elif isinstance(operation, ChapterMerge):
                change = chapters.merge_chapters(package, operation, overlay, deletions)
            elif isinstance(operation, ChapterRemove):
                change = chapters.remove_chapter(package, operation, overlay, deletions)
            elif isinstance(operation, AssetEdit):
                change = edit_asset(package, operation, overlay, additions, deletions, inputs)
            elif isinstance(operation, AnchorRename):
                change = references.rename_anchor(package, operation, overlay)
            elif isinstance(operation, NodeMoveBetween):
                change = chapters.move_between(package, operation, overlay)
            elif isinstance(operation, StyleCopyBetween):
                change = stylesheets.copy_style_between(package, operation, overlay)
            elif isinstance(operation, ResourceRename):
                change = references.rename_resource(package, operation, overlay, renames)
            elif isinstance(operation, (FontEmbed, FontReplace)):
                if isinstance(operation, FontEmbed):
                    change = fonts.embed_font(package, operation, overlay, additions)
                else:
                    change = fonts.replace_font(package, operation, overlay)
                inputs.append((Path(operation.font).absolute(), operation.font_sha256))
            elif isinstance(operation, ImageTransform):
                change = images.transform_image(package, operation, additions)
            elif isinstance(operation, (RuleEdit, DeclarationEdit)) and operation.path is None:
                if styles is None:
                    styles = stylesheets.StyleEdits(package)
                assert styles is not None
                change, reference_free = styles.replace(operation)
                structural = structural or not reference_free
            elif isinstance(operation, (PackageAttribute, SpineItemEdit)):
                change = edit_package(package, operation)
            elif isinstance(operation, SpineReorder):
                change = package.reorder(operation)
            elif isinstance(operation, (NavigationTreeEdit, NavigationRename)):
                change = (
                    navigation.edit_tree(document_edits(), operation)
                    if isinstance(operation, NavigationTreeEdit)
                    else navigation.rename(document_edits(), operation)
                )
            elif isinstance(operation, DocumentOperation):
                change = apply_document_edit(document_edits(), operation, text_digests, index)
            else:
                change = package.replace(operation)
            if change is not None:
                changes.append(change)
            if resource_operation:
                flush()
        except EPUBError as exc:
            operation_error(exc, index, operation)
            raise
    flush()
    if package.version == "2.0":
        changes.extend(upgrade(package, additions, overlay))
        flush()
    return structural
