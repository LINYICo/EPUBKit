from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from epubkit import models
from epubkit.book import archive as storage
from epubkit.book.archive import ArchiveView
from epubkit.book.package import Package
from epubkit.models import Change, EPUBError, edit
from epubkit.models.query import QueryOptions, operation_error
from epubkit.publication.atomic import mark_published, output_path, validate_and_publish
from epubkit.tools.content import editing
from epubkit.tools.content.document import ContentEdits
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
    request: models.EditRequest,
    *,
    prepare: bool = False,
    staged_queries: list[QueryOptions] | None = None,
) -> models.EditResult:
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
        storage.verify_input_digests(
            [(source, request.source_sha256)], "Source changed during execution"
        )
        storage.verify_input_digests(inputs, "Chapter input changed during execution")

    with storage.open_regular(source) as stream:
        storage.require_source_digest(
            request.source_sha256, storage.digest(stream), "Source SHA-256 differs from request"
        )
        with ZipFile(stream) as archive:
            container_issue = storage.check_archive(archive, repairable=request.repair_mimetype)
            view = ArchiveView(archive)
            package = Package(view)
            if package.protected and not (
                request.operations and isinstance(request.operations[0], models.FontDeobfuscate)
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
            result = models.EditResult(
                path=str(output if changes else source),
                version=package.version,
                changed=bool(changes),
                changes=changes,
                validated=False,
                staged_results=engine.query_many(package, staged_queries, source=request.source)
                if staged_queries
                else None,
            )
            if not changes:
                verify_source()
                return result

            if package.dirty or package.version == "3.0":
                data, modified = package.serialize_changed()
                view.apply({package.path: data}, {}, {}, set())
                if modified is not None:
                    result.changes.append(modified)
            with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
                candidate = Path(temporary) / "candidate.epub"
                view.write(candidate)
                with ZipFile(candidate) as changed_archive:
                    storage.check_archive(changed_archive)
                    if structural:
                        references.check_references(Package(changed_archive))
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


def stage_edits(
    request: models.EditRequest,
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
    text_digests = editing.text_bindings(request.operations)
    for index, op in enumerate(request.operations):
        try:
            editing.prepare_edit(op, text_digests)
            resource_operation = isinstance(op, edit.ResourceOperation)
            if resource_operation:
                flush()
                structural |= isinstance(op, edit.StructuralResource)
            if isinstance(op, models.FontDeobfuscate):
                if index != 0 or request.allow_existing_errors:
                    raise EPUBError(
                        "PROTECTED_BOOK", "Obfuscation removal must be first and strictly validated"
                    )
                changes.extend(fonts.remove_obfuscation(package, op, overlay, deletions))
                flush()
                package.protected = False
                continue
            if isinstance(op, models.MetadataAdd):
                change = package.add(op)
            elif isinstance(op, models.MetadataRemove):
                change = package.remove(op)
            elif isinstance(op, models.MetadataNodeEdit):
                change = metadata.edit_metadata(package, op)
            elif isinstance(op, models.IdentifierReplace):
                change = metadata.replace_identifier(document_edits(), op)
            elif isinstance(op, models.CoverSet):
                change = images.set_cover(package, op)
            elif isinstance(op, models.CoverReplace):
                structural |= op.destination is not None
                change = images.replace_cover(package, overlay, op, additions)
                inputs.append((Path(op.image).absolute(), op.image_sha256))
            elif isinstance(op, models.ChapterAdd):
                change = chapters.add_chapter(package, op, overlay, additions, inputs)
            elif isinstance(op, models.ChapterSplit):
                change = chapters.split_chapter(package, op, overlay, additions)
            elif isinstance(op, models.ChapterMerge):
                change = chapters.merge_chapters(package, op, overlay, deletions)
            elif isinstance(op, models.ChapterRemove):
                change = chapters.remove_chapter(package, op, overlay, deletions)
            elif isinstance(op, models.AssetEdit):
                change = edit_asset(package, op, overlay, additions, deletions, inputs)
            elif isinstance(op, models.AnchorRename):
                change = references.rename_anchor(package, op, overlay)
            elif isinstance(op, models.NodeMoveBetween):
                change = chapters.move_between(package, op, overlay)
            elif isinstance(op, models.StyleCopyBetween):
                change = stylesheets.copy_style_between(package, op, overlay)
            elif isinstance(op, models.ResourceRename):
                change = references.rename_resource(package, op, overlay, renames)
            elif isinstance(op, edit.FontWrite):
                if isinstance(op, models.FontEmbed):
                    change = fonts.embed_font(package, op, overlay, additions)
                else:
                    change = fonts.replace_font(package, op, overlay)
                inputs.append((Path(op.font).absolute(), op.font_sha256))
            elif isinstance(op, models.ImageTransform):
                change = images.transform_image(package, op, additions)
            elif isinstance(op, (models.RuleEdit, models.DeclarationEdit)) and op.path is None:
                if styles is None:
                    styles = stylesheets.StyleEdits(package)
                assert styles is not None
                change, reference_free = styles.replace(op)
                structural |= isinstance(op, models.RuleEdit) or not reference_free
            elif isinstance(op, (models.PackageAttribute, models.SpineItemEdit)):
                change = edit_package(package, op)
            elif isinstance(op, models.SpineReorder):
                change = package.reorder(op)
            elif isinstance(op, models.NavigationTreeEdit):
                structural = True
                change = navigation.edit_tree(document_edits(), op)
            elif isinstance(op, models.NavigationRename):
                change = navigation.rename(document_edits(), op)
            elif isinstance(op, edit.DocumentOperation):
                structural |= not isinstance(op, edit.TextEdit)
                change = editing.apply_document_edit(document_edits(), op, text_digests, index)
            else:
                change = package.replace(op)
            if change is not None:
                changes.append(change)
            if resource_operation:
                flush()
        except EPUBError as exc:
            operation_error(exc, index, op)
            raise
    flush()
    if package.version == "2.0":
        changes.extend(upgrade(package, additions, overlay))
        flush()
    return structural
