import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import pytest
from PIL import Image
from typer.testing import CliRunner

from epubkit.book.archive import ArchiveView, path_digest
from epubkit.cli import app
from epubkit.draft import (
    DraftAssetPut,
    DraftAssetRemove,
    DraftBackup,
    DraftChapterPut,
    DraftCoverSet,
    DraftCreate,
    DraftEdit,
    DraftMetadata,
    DraftMetadataSet,
    DraftOperation,
    DraftPublish,
    DraftQuery,
    DraftRecover,
    DraftReorder,
    DraftUndo,
    backup_draft,
    create_draft,
    edit_draft,
    publish_draft,
    query_draft,
    recover_draft,
    undo_draft,
    workspace,
)
from epubkit.models import (
    ChapterMerge,
    ChapterSplit,
    CreateChapter,
    CreateCover,
    CreateImage,
    CreateMetadata,
    CreateRequest,
    CreateStylesheet,
    EPUBError,
    NodeMoveBetween,
    PreviewAction,
    QueryRequest,
    QueryResult,
    RuleEdit,
    TextReplace,
    Viewport,
)
from epubkit.preview import action
from epubkit.publication.build import publication_resources
from epubkit.tools.content import document


def new_draft(tmp_path: Path, fixed: bool = False) -> Path:
    path = tmp_path / "book.epubkit"
    result = create_draft(
        DraftCreate(
            operation="draft.create",
            output=str(path),
            metadata=DraftMetadata(title="Book", language="en", creators=["Author"]),
            layout="pre-paginated" if fixed else "reflowable",
        )
    )
    assert result["revision"] == 0
    return path


def chapter(
    tmp_path: Path, name: str, fixed: bool = False, *, text: str = "Text 猫"
) -> DraftChapterPut:
    source = tmp_path / f"{name}.txt"
    source.write_text(text, encoding="utf-8")
    return DraftChapterPut(
        operation="draft.chapter_put",
        id=name,
        chapter=CreateChapter(
            title=name,
            filename=f"{name}.xhtml",
            source=str(source),
            sha256=path_digest(source),
            format="txt",
            viewport=Viewport(width=600, height=800) if fixed else None,
        ),
    )


@pytest.mark.epubcheck
@pytest.mark.parametrize("fixed", [False, True])
def test_draft_roundtrip_with_epubcheck(tmp_path: Path, fixed: bool) -> None:
    path = new_draft(tmp_path, fixed)
    first = chapter(tmp_path, "first", fixed)
    second = chapter(tmp_path, "second", fixed)
    image = tmp_path / "cover.png"
    with Image.new("RGB", (40, 60), "blue") as bitmap:
        bitmap.save(image)
    css = tmp_path / "style.css"
    css.write_text("p { color: red; }", encoding="utf-8")
    result = edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=0,
            operations=[
                first,
                second,
                DraftReorder(operation="draft.reorder", order=["second", "first"]),
                DraftAssetPut(
                    operation="draft.asset_put",
                    asset=CreateImage(
                        source=str(image),
                        sha256=path_digest(image),
                        filename="cover.png",
                    ),
                ),
                DraftAssetPut(
                    operation="draft.asset_put",
                    asset=CreateStylesheet(
                        source=str(css),
                        sha256=path_digest(css),
                        filename="style.css",
                    ),
                ),
                DraftCoverSet(
                    operation="draft.cover_set",
                    cover=CreateCover(
                        filename="cover.png",
                        title="Cover",
                        alt="Cover art",
                        viewport=Viewport(width=600, height=800) if fixed else None,
                    ),
                ),
            ],
        )
    )
    assert result["revision"] == 1
    first_path = Path(first.chapter.source)
    first_path.unlink()
    Path(second.chapter.source).unlink()
    image.unlink()
    css.unlink()
    summary = query_draft(DraftQuery(operation="draft.query", source=str(path)))
    assert summary["revision"] == 1 and summary["chapter_count"] == 2
    rows = query_draft(
        DraftQuery(operation="draft.query", source=str(path), kind="chapters", limit=1)
    )
    assert rows["next_offset"] == 1
    text = query_draft(
        DraftQuery(
            operation="draft.query",
            source=str(path),
            kind="text",
            resource="EPUB/text/first.xhtml",
        )
    )
    assert "Text 猫" in str(text["text"])
    before = path_digest(path)
    output = tmp_path / "book.epub"
    result = publish_draft(
        DraftPublish(
            operation="draft.publish",
            source=str(path),
            expected_revision=1,
            output=str(output),
        )
    )
    assert result.validated and result.published
    assert path_digest(path) == before
    with ZipFile(output) as archive:
        assert b"Text " in archive.read("EPUB/text/first.xhtml")
        assert "EPUB/images/cover.png" in archive.namelist()
        assert archive.read("EPUB/styles/style.css") == b"p { color: red; }"
        opf = archive.read("EPUB/book.opf")
        assert b"cover-image" in opf
        assert (b"pre-paginated" in opf) == fixed


def test_draft_rollback_and_revision(tmp_path: Path) -> None:
    path = new_draft(tmp_path)
    first = chapter(tmp_path, "first")
    before = path_digest(path)
    with pytest.raises(EPUBError, match="exact chapter order"):
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source=str(path),
                expected_revision=0,
                operations=[
                    first,
                    DraftReorder(operation="draft.reorder", order=["missing"]),
                ],
            )
        )
    assert path_digest(path) == before
    summary = query_draft(DraftQuery(operation="draft.query", source=str(path)))
    assert summary["revision"] == 0 and summary["chapter_count"] == 0
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=0,
            operations=[first],
        )
    )
    with pytest.raises(EPUBError) as error:
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source=str(path),
                expected_revision=0,
                operations=[
                    DraftMetadataSet(
                        operation="draft.metadata_set",
                        metadata=DraftMetadata(title="Stale", language="en"),
                    )
                ],
            )
        )
    assert error.value.code == "STALE_DRAFT"
    assert error.value.details is not None
    assert error.value.details["recovery"] == {
        "action": "review_and_requery",
        "source_kind": "draft",
        "query": {"kind": "summary"},
    }
    assert (
        query_draft(DraftQuery(operation="draft.query", source=str(path)))["revision"]
        == 1
    )


@pytest.mark.epubcheck
def test_draft_accessibility_metadata_and_external_link(tmp_path: Path) -> None:
    path = new_draft(tmp_path)
    first = chapter(tmp_path, "first")
    source = Path(first.chapter.source)
    source.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
        '<head><title>First</title></head><body><p><a href="https://example.com">'
        "Link</a></p></body></html>",
        encoding="utf-8",
    )
    first.chapter.format = "xhtml"
    first.chapter.sha256 = path_digest(source)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=0,
            operations=[
                first,
                DraftMetadataSet(
                    operation="draft.metadata_set",
                    metadata=DraftMetadata(
                        title="Book",
                        language="en",
                        extra=[
                            CreateMetadata(field="schema:accessMode", value="textual"),
                            CreateMetadata(
                                field="schema:accessibilityFeature",
                                value="structuralNavigation",
                            ),
                            CreateMetadata(
                                field="schema:accessibilityHazard", value="none"
                            ),
                        ],
                    ),
                ),
            ],
        )
    )
    before = path_digest(path)
    output = tmp_path / "book.epub"
    result = publish_draft(
        DraftPublish(
            operation="draft.publish",
            source=str(path),
            expected_revision=1,
            output=str(output),
        )
    )
    assert result.validated and path_digest(path) == before
    with ZipFile(output) as archive:
        assert b'schema:accessMode">textual' in archive.read("EPUB/book.opf")
        assert b'href="https://example.com"' in archive.read("EPUB/text/first.xhtml")


@pytest.mark.parametrize("kind", ["chapters", "resources"])
def test_draft_inventory_resource_filter(tmp_path: Path, kind: str) -> None:
    path = new_draft(tmp_path)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=0,
            operations=[chapter(tmp_path, "first"), chapter(tmp_path, "second")],
        )
    )
    request = DraftQuery.model_validate(
        {
            "operation": "draft.query",
            "source": str(path),
            "kind": kind,
            "resource": "EPUB/text/second.xhtml",
            "limit": 1,
        }
    )
    original = path_digest(path)
    result = query_draft(request)
    rows = result[kind]
    assert isinstance(rows, list) and len(rows) == 1
    assert rows[0]["resource" if kind == "chapters" else "path"] == (
        "EPUB/text/second.xhtml"
    )
    assert result["revision"] == 1 and result["next_offset"] is None
    for update in ({"resource": "absent.xhtml"}, {"offset": 1}):
        empty = query_draft(request.model_copy(update=update))
        assert empty[kind] == [] and empty["next_offset"] is None
    assert path_digest(path) == original


@pytest.mark.parametrize("missing", [True, False])
def test_draft_chapter_filename_required_before_edit(
    tmp_path: Path, missing: bool
) -> None:
    path = new_draft(tmp_path)
    operation = chapter(tmp_path, "first")
    data = operation.model_dump()
    if missing:
        del data["chapter"]["filename"]
    else:
        data["chapter"]["filename"] = None
    payload = {
        "operation": "draft.edit",
        "source": str(path),
        "expected_revision": 0,
        "operations": [data],
    }
    request_file = tmp_path / "edit.json"
    request_file.write_text(json.dumps(payload), encoding="utf-8")
    before = path_digest(path)
    response = CliRunner().invoke(app, ["execute", str(request_file)])
    assert response.exit_code == 1
    error = json.loads(response.stdout)
    assert error["error"]["code"] == "INVALID_INPUT"
    assert error["details"]["operation_index"] == 0
    assert path_digest(path) == before
    payload["operations"] = [operation.model_dump()]
    result = edit_draft(DraftEdit.model_validate(payload))
    assert result["revision"] == 1


def test_stale_chapter_recovery_reports_committed_digest(tmp_path: Path) -> None:
    path = new_draft(tmp_path)
    first = chapter(tmp_path, "first")
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=0,
            operations=[first],
        )
    )
    chapters = query_draft(
        DraftQuery(operation="draft.query", source=str(path), kind="chapters")
    )
    rows = chapters["chapters"]
    assert isinstance(rows, list)
    before = path_digest(path)
    with pytest.raises(EPUBError) as error:
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source=str(path),
                expected_revision=1,
                operations=[first],
            )
        )
    assert error.value.code == "STALE_TARGET"
    details = error.value.details
    assert details is not None
    assert details["actual"] == {
        "resource": "EPUB/text/first.xhtml",
        "expected_sha256": rows[0]["sha256"],
    }
    assert details["recovery"] == {
        "action": "review_and_requery",
        "source_kind": "draft",
        "prefix_count": 0,
        "query": {"kind": "chapters"},
    }
    assert path_digest(path) == before


def test_empty_draft_cannot_publish(tmp_path: Path) -> None:
    path = new_draft(tmp_path)
    output = tmp_path / "empty.epub"
    before = path_digest(path)
    with pytest.raises(EPUBError, match="Add a chapter"):
        publish_draft(
            DraftPublish(
                operation="draft.publish",
                source=str(path),
                expected_revision=0,
                output=str(output),
            )
        )
    assert not output.exists() and path_digest(path) == before


def test_native_draft_edits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = new_draft(tmp_path)
    css = tmp_path / "style.css"
    css.write_text("p { color: red; }", encoding="utf-8")
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=0,
            operations=[
                chapter(tmp_path, "first"),
                DraftAssetPut(
                    operation="draft.asset_put",
                    asset=CreateStylesheet(
                        source=str(css),
                        sha256=path_digest(css),
                        filename="style.css",
                    ),
                ),
            ],
        )
    )

    def native(request: QueryRequest) -> dict[str, object]:
        return query_draft(
            DraftQuery(
                operation="draft.query",
                source=str(path),
                kind="native",
                native=request,
            )
        )

    matches = native(
        QueryRequest(
            source=str(path),
            kind="content",
            resource="EPUB/text/first.xhtml",
            text="Text",
        )
    )
    empty = DraftQuery(
        operation="draft.query",
        source=str(path),
        kind="native",
        native=QueryRequest(
            source=str(path),
            resource="EPUB/text/first.xhtml",
            text="no such text",
        ),
    )
    expected_empty = {
        "revision": 1,
        "matches": [],
        "issues": [],
        "next_offset": None,
    }
    assert query_draft(empty) == expected_empty
    request_file = tmp_path / "query.json"
    request_file.write_text(empty.model_dump_json(), encoding="utf-8")
    for flags in ([], ["--compact"]):
        response = CliRunner().invoke(app, ["query", str(request_file), *flags])
        assert response.exit_code == 0
        assert json.loads(response.stdout) == expected_empty
    nodes = QueryRequest(
        source=str(path), resource="EPUB/text/first.xhtml", kind="nodes", limit=1
    )
    page = native(nodes)
    assert page["next_offset"] == 1 and page["issues"] == []
    end = native(nodes.model_copy(update={"offset": 100}))
    assert end["nodes"] == [] and end["next_offset"] is None
    styles = native(
        QueryRequest(
            source=str(path),
            kind="style_inventory",
            resource="EPUB/styles/style.css",
            selector="h6",
        )
    )
    assert styles == {
        "revision": 1,
        "style_inventory": [],
        "issues": [],
        "next_offset": None,
    }
    rules = native(
        QueryRequest(source=str(path), kind="rules", resource="EPUB/styles/style.css")
    )
    match = QueryResult.model_validate({"matches": matches["matches"]}).matches[0]
    checksum = QueryResult.model_validate(
        {"stylesheet_sha256": rules["stylesheet_sha256"]}
    ).stylesheet_sha256
    assert checksum is not None
    inventory = native(
        QueryRequest(
            source=str(path),
            kind="style_inventory",
            resource="EPUB/styles/style.css",
            selector="p",
        )
    )
    row = QueryResult.model_validate(
        {"style_inventory": inventory["style_inventory"]}
    ).style_inventory[0]
    assert (row.rule_path, row.index, row.property, row.value, row.expected_sha256) == (
        [0],
        1,
        "color",
        "red",
        checksum,
    )
    operations: list[DraftOperation] = [
        TextReplace(
            operation="content.replace_text",
            target=match.target,
            slot_sha256=match.slot_sha256,
            offset=match.offset,
            expected=match.expected,
            value="Edited",
        ),
        TextReplace.model_validate(
            {
                "operation": "content.replace_text",
                "target": match.target.model_dump(),
                "slot_sha256": {"operation_index": 0},
                "offset": match.offset,
                "expected": "Edited",
                "value": "Edited Again",
            }
        ),
        RuleEdit(
            operation="style.rule_replace",
            resource="EPUB/styles/style.css",
            expected_sha256=checksum,
            index=0,
            css="p { color: blue; }",
        ),
    ]
    parse = document.parse_document
    parsed = []

    def record_parse(data: bytes, parser: object = None) -> object:
        parsed.append(data)
        return parse(data, parser)

    monkeypatch.setattr(document, "parse_document", record_parse)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=1,
            operations=operations,
        )
    )
    assert len(parsed) == 1
    assert "Edited Again" in str(
        query_draft(
            DraftQuery(
                operation="draft.query",
                source=str(path),
                kind="text",
                resource="EPUB/text/first.xhtml",
            )
        )["text"]
    )
    assert "blue" in str(
        query_draft(
            DraftQuery(
                operation="draft.query",
                source=str(path),
                kind="text",
                resource="EPUB/styles/style.css",
            )
        )["text"]
    )
    before = path_digest(path)
    with pytest.raises(EPUBError, match="Text slot digest"):
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source=str(path),
                expected_revision=2,
                operations=operations,
            )
        )
    assert path_digest(path) == before


def no_materialization(*args: object, **kwargs: object) -> None:
    pytest.fail("Draft snapshot attempted to materialize a temporary file")


def test_draft_removal_and_reference_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = new_draft(tmp_path)
    chapter_source = tmp_path / "first.xhtml"
    chapter_source.write_text(
        '<html xmlns="http://www.w3.org/1999/xhtml" lang="en" xml:lang="en">'
        '<head><title>First</title><link rel="stylesheet" href="../styles/a.css"/>'
        "</head><body><p>Text</p></body></html>",
        encoding="utf-8",
    )
    stylesheet = tmp_path / "a.css"
    stylesheet.write_text("p { color: red; }", encoding="utf-8")
    digest = path_digest(stylesheet)
    resource = "EPUB/styles/a.css"
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[
                DraftChapterPut(
                    operation="draft.chapter_put",
                    id="first",
                    chapter=CreateChapter(
                        source=str(chapter_source),
                        sha256=path_digest(chapter_source),
                        title="First",
                        format="xhtml",
                        filename="first.xhtml",
                    ),
                ),
                DraftAssetPut(
                    operation="draft.asset_put",
                    asset=CreateStylesheet(
                        source=str(stylesheet), sha256=digest, filename="a.css"
                    ),
                ),
            ],
        )
    )
    query = DraftQuery(
        operation="draft.query",
        source=str(source),
        kind="references",
        resource=resource,
    )

    with monkeypatch.context() as guard:
        guard.setattr("epubkit.draft.snapshot.TemporaryDirectory", no_materialization)
        guard.setattr(Path, "write_bytes", no_materialization)
        refs = query_draft(query)
    assert resource in str(refs["references"])
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=1,
            operations=[
                DraftAssetRemove(
                    operation="draft.asset_remove",
                    resource=resource,
                    expected_sha256=digest,
                )
            ],
        )
    )
    refs = query_draft(query)
    assert refs["revision"] == 2 and refs["issues"]
    output = tmp_path / "invalid.epub"
    with pytest.raises(EPUBError, match="unresolved references"):
        publish_draft(
            DraftPublish(
                operation="draft.publish",
                source=str(source),
                expected_revision=2,
                output=str(output),
            )
        )
    assert not output.exists()


def test_draft_backup_restore_and_integrity(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[chapter(tmp_path, "first")],
        )
    )
    backup = tmp_path / "backup.epubkit"
    restored = tmp_path / "restored.epubkit"
    before = path_digest(source)
    result = backup_draft(
        DraftBackup(
            operation="draft.backup",
            source=str(source),
            expected_revision=1,
            output=str(backup),
        )
    )
    assert result["sha256"] == path_digest(backup)
    assert path_digest(source) == before
    backup_draft(
        DraftBackup(
            operation="draft.restore",
            source=str(backup),
            expected_revision=1,
            output=str(restored),
        )
    )
    assert query_draft(
        DraftQuery(operation="draft.query", source=str(restored), kind="integrity")
    )["accepted"]
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(restored),
            expected_revision=1,
            operations=[
                DraftMetadataSet(
                    operation="draft.metadata_set",
                    metadata=DraftMetadata(title="Restored", language="en"),
                )
            ],
        )
    )
    assert path_digest(source) == before
    assert path_digest(backup) == result["sha256"]
    connection = sqlite3.connect(restored, autocommit=True)
    try:
        connection.execute("UPDATE resources SET data=?", (b"corrupt",))
    finally:
        connection.close()
    with pytest.raises(EPUBError, match="Resource digest mismatch"):
        query_draft(
            DraftQuery(operation="draft.query", source=str(restored), kind="integrity")
        )
    rejected = tmp_path / "rejected.epubkit"
    with pytest.raises(EPUBError, match="Resource digest mismatch"):
        backup_draft(
            DraftBackup(
                operation="draft.backup",
                source=str(restored),
                expected_revision=2,
                output=str(rejected),
            )
        )
    assert not rejected.exists()


@pytest.mark.parametrize("stale", [False, True])
def test_draft_preview(tmp_path: Path, accept_candidate: None, stale: bool) -> None:
    source = new_draft(tmp_path)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[chapter(tmp_path, "first")],
        )
    )
    output = tmp_path / "approved.epub"
    result = publish_draft(
        DraftPublish(
            operation="draft.publish",
            source=str(source),
            expected_revision=1,
            output=str(output),
            prepare=True,
        )
    )
    assert not result.published and not result.validated
    assert result.preview is not None and not output.exists()
    candidate = Path(result.preview.candidate)
    assert candidate.exists()
    approval = PreviewAction(
        operation="transaction.commit",
        output=str(output),
        token=result.preview.token,
        manifest_sha256=result.preview.manifest_sha256,
    )
    if stale:
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source=str(source),
                expected_revision=1,
                operations=[
                    DraftMetadataSet(
                        operation="draft.metadata_set",
                        metadata=DraftMetadata(title="Changed", language="en"),
                    )
                ],
            )
        )
        with pytest.raises(EPUBError) as error:
            action(approval)
        assert error.value.code == "STALE_SOURCE"
        assert not output.exists()
    else:
        published = action(approval)
        assert published.validated and published.published
        assert path_digest(output) == result.preview.candidate_sha256
    assert not candidate.exists()


def test_draft_storage_policy(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    with workspace(str(source), write=True) as db:
        assert db.in_transaction and db.autocommit
        for pragma, expected in {
            "application_id": 0x45504B54,
            "user_version": 1,
            "foreign_keys": 1,
            "trusted_schema": 0,
            "journal_mode": "delete",
            "synchronous": 2,
        }.items():
            assert db.execute(f"PRAGMA {pragma}").fetchone()[0] == expected
        tables = {
            row["name"]: row["strict"]
            for row in db.execute("PRAGMA table_list")
            if not row["name"].startswith("sqlite_")
        }
        assert tables == dict.fromkeys(
            ("book", "metadata", "chapters", "resources", "revisions"), 1
        )


def test_unknown_draft_schema_rejected(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    connection = sqlite3.connect(source, autocommit=True)
    try:
        connection.execute("PRAGMA user_version=999")
    finally:
        connection.close()
    with pytest.raises(EPUBError, match="Unsupported draft identity or schema"):
        query_draft(DraftQuery(operation="draft.query", source=str(source)))


@pytest.mark.parametrize(("disk_fallback", "count"), [(False, 50), (True, 1)])
def test_draft_split_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disk_fallback: bool, count: int
) -> None:
    source = new_draft(tmp_path)
    order = ["first", *(f"extra-{i}" for i in range(1, count))]
    text = "Synthetic chapter 猫.\n" * 1000
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[chapter(tmp_path, name, text=text) for name in order],
        )
    )

    if disk_fallback:

        def exhausted(*args: object, **kwargs: object) -> None:
            raise EPUBError("RESOURCE_LIMIT", "Staged resource bytes exceed limit")

        monkeypatch.setattr(ArchiveView, "apply", exhausted)
    else:
        monkeypatch.setattr(
            "epubkit.draft.snapshot.TemporaryDirectory", no_materialization
        )
    monkeypatch.setattr(Path, "write_bytes", no_materialization)
    resource = "EPUB/text/first.xhtml"
    second = "EPUB/text/second.xhtml"

    def digest(path: str) -> str:
        result = query_draft(
            DraftQuery(
                operation="draft.query",
                source=str(source),
                kind="text",
                resource=path,
            )
        )
        return str(result["sha256"])

    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=1,
            operations=[
                ChapterSplit(
                    operation="chapter.split",
                    resource=resource,
                    expected_sha256=digest(resource),
                    expected_order=order,
                    boundary=500,
                    destination=second,
                    id="second",
                    title="Second",
                )
            ],
        )
    )
    summary = query_draft(DraftQuery(operation="draft.query", source=str(source)))
    assert summary["chapter_count"] == count + 1
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=2,
            operations=[
                ChapterMerge(
                    operation="chapter.merge",
                    resource=resource,
                    expected_sha256=digest(resource),
                    following=second,
                    following_sha256=digest(second),
                    expected_order=["first", "second", *order[1:]],
                )
            ],
        )
    )
    summary = query_draft(DraftQuery(operation="draft.query", source=str(source)))
    assert summary["chapter_count"] == count and summary["revision"] == 3


def test_draft_move_between_chapters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = new_draft(tmp_path)
    first = chapter(tmp_path, "first")
    second = chapter(tmp_path, "second")
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[first, second],
        )
    )

    monkeypatch.setattr("epubkit.draft.snapshot.TemporaryDirectory", no_materialization)
    monkeypatch.setattr(Path, "write_bytes", no_materialization)

    def nodes(resource: str, xpath: str) -> QueryResult:
        result = query_draft(
            DraftQuery(
                operation="draft.query",
                source=str(source),
                kind="native",
                native=QueryRequest(
                    source=str(source),
                    kind="nodes",
                    resource=resource,
                    xpath=xpath,
                ),
            )
        )
        return QueryResult.model_validate({"nodes": result.get("nodes", [])})

    first_resource = "EPUB/text/first.xhtml"
    second_resource = "EPUB/text/second.xhtml"
    target = nodes(first_resource, "//h:p").nodes[0]
    parent = nodes(second_resource, "//h:body").nodes[0]
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=1,
            operations=[
                NodeMoveBetween(
                    operation="content.node_move_between",
                    resource=first_resource,
                    destination=second_resource,
                    path=target.path,
                    expected_sha256=target.sha256,
                    parent_path=parent.path,
                    parent_sha256=parent.sha256,
                    position=0,
                )
            ],
        )
    )
    assert not nodes(first_resource, "//h:p").nodes
    assert len(nodes(second_resource, "//h:p").nodes) == 2


@pytest.mark.parametrize("size", [5_000_000, 10_000_000, 20_000_000])
def test_interrupted_draft_recovery(tmp_path: Path, size: int) -> None:
    source = new_draft(tmp_path)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[chapter(tmp_path, "first")],
        )
    )
    before = query_draft(DraftQuery(operation="draft.query", source=str(source)))
    code = """
import os
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1], autocommit=True)
connection.execute("PRAGMA cache_size=8")
connection.execute("BEGIN IMMEDIATE")
connection.execute("UPDATE resources SET data=zeroblob(?)", (int(sys.argv[2]),))
connection.execute("UPDATE book SET revision=99")
os._exit(17)
"""
    result = subprocess.run(
        [sys.executable, "-c", code, str(source), str(size)],
        check=False,
        timeout=30,
    )
    assert result.returncode == 17
    journal = source.with_name(source.name + "-journal")
    assert journal.exists()
    interrupted = path_digest(source)
    journal_digest = path_digest(journal)
    with pytest.raises(EPUBError) as error:
        query_draft(DraftQuery(operation="draft.query", source=str(source)))
    assert error.value.code == "DRAFT_RECOVERY_REQUIRED"
    assert path_digest(source) == interrupted
    assert path_digest(journal) == journal_digest
    recovered = recover_draft(
        DraftRecover(operation="draft.recover", source=str(source), expected_revision=1)
    )
    assert recovered["accepted"] and recovered["revision"] == 1
    assert (
        query_draft(DraftQuery(operation="draft.query", source=str(source))) == before
    )
    assert not journal.exists()
    assert query_draft(
        DraftQuery(operation="draft.query", source=str(source), kind="integrity")
    )["accepted"]
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=1,
            operations=[
                DraftMetadataSet(
                    operation="draft.metadata_set",
                    metadata=DraftMetadata(title="Continued", language="en"),
                )
            ],
        )
    )
    assert (
        query_draft(DraftQuery(operation="draft.query", source=str(source)))["revision"]
        == 2
    )


def test_checkpoint_undo_preserves_history(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[chapter(tmp_path, "first")],
        )
    )
    checkpoint = tmp_path / "saved.epubkit"
    backup_draft(
        DraftBackup(
            operation="draft.backup",
            source=str(source),
            expected_revision=1,
            output=str(checkpoint),
        )
    )
    checksum = path_digest(checkpoint)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=1,
            operations=[
                chapter(tmp_path, "second"),
                DraftMetadataSet(
                    operation="draft.metadata_set",
                    metadata=DraftMetadata(title="Changed", language="en"),
                ),
            ],
        )
    )
    before = path_digest(source)
    request = DraftUndo(
        operation="draft.undo",
        source=str(source),
        expected_revision=2,
        checkpoint=str(checkpoint),
        checkpoint_revision=1,
        checkpoint_sha256=checksum,
    )
    with pytest.raises(EPUBError, match="digest differs"):
        undo_draft(request.model_copy(update={"checkpoint_sha256": "0" * 64}))
    assert path_digest(source) == before
    result = undo_draft(request)
    assert result["revision"] == 3 and result["restored_revision"] == 1
    assert path_digest(checkpoint) == checksum
    summary = query_draft(DraftQuery(operation="draft.query", source=str(source)))
    assert summary["chapter_count"] == 1
    assert (
        summary["metadata"]
        == DraftMetadata(title="Book", language="en", creators=["Author"]).model_dump()
    )
    history = query_draft(
        DraftQuery(operation="draft.query", source=str(source), kind="history")
    )
    assert history["history"] == [
        {"revision": 3, "operations": ["draft.undo", "checkpoint:1"]},
        {"revision": 2, "operations": ["draft.chapter_put", "draft.metadata_set"]},
        {"revision": 1, "operations": ["draft.chapter_put"]},
        {"revision": 0, "operations": []},
    ]


@pytest.mark.parametrize("kind", ["chapter", "asset"])
def test_stale_draft_input_digest(tmp_path: Path, kind: str) -> None:
    path = new_draft(tmp_path)
    first = chapter(tmp_path, "first")
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(path),
            expected_revision=0,
            operations=[first],
        )
    )
    before = path_digest(path)
    source = tmp_path / "third.txt"
    source.write_text("Changed", encoding="utf-8")
    actual = path_digest(source)
    expected = "0" * 64
    invalid: DraftOperation
    if kind == "chapter":
        invalid = DraftChapterPut(
            operation="draft.chapter_put",
            id="third",
            chapter=CreateChapter(
                title="Third",
                source=str(source),
                sha256=expected,
                format="txt",
                filename="third.xhtml",
            ),
        )
    else:
        invalid = DraftAssetPut(
            operation="draft.asset_put",
            asset=CreateStylesheet(
                source=str(source), sha256=expected, filename="style.css"
            ),
        )
    request = DraftEdit(
        operation="draft.edit",
        source=str(path),
        expected_revision=1,
        operations=[chapter(tmp_path, "second"), invalid],
    )
    request_file = tmp_path / "request.json"
    request_file.write_text(request.model_dump_json(), encoding="utf-8")
    response = CliRunner().invoke(app, ["execute", str(request_file)])
    assert response.exit_code == 1
    payload = json.loads(response.stdout)
    assert payload["error"]["code"] == "STALE_SOURCE"
    details = payload["details"]
    assert details["expected"] == expected
    assert details["actual"] == actual
    assert details["operation_index"] == 1
    assert details["operation"] == invalid.operation
    assert details["target_expected"] == {"expected_sha256": None}
    assert path_digest(path) == before and path_digest(source) == actual
    summary = query_draft(
        DraftQuery(operation="draft.query", source=str(path), kind="summary")
    )
    assert summary["revision"] == 1


def test_snapshot_hashes_resource_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = new_draft(tmp_path)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[chapter(tmp_path, "first")],
        )
    )
    with closing(sqlite3.connect(source)) as connection:
        data = connection.execute(
            "SELECT data FROM resources WHERE path='EPUB/text/first.xhtml'"
        ).fetchone()[0]
    original = hashlib.sha256
    calls = []

    def sha256(value: bytes = b"", *, usedforsecurity: bool = True):
        if value == data:
            calls.append(value)
        return original(value, usedforsecurity=usedforsecurity)

    monkeypatch.setattr(hashlib, "sha256", sha256)
    result = query_draft(
        DraftQuery(operation="draft.query", source=str(source), kind="references")
    )
    assert result["coverage_complete"]
    assert len(calls) == 1


def test_snapshot_input_digest_diagnostics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = new_draft(tmp_path)
    edit_draft(
        DraftEdit(
            operation="draft.edit",
            source=str(source),
            expected_revision=0,
            operations=[chapter(tmp_path, "first")],
        )
    )
    before = path_digest(source)
    expected = "0" * 64

    def stale_snapshot(
        plan: CreateRequest, reader: Callable[[str, str, int, str], tuple[Path, bytes]]
    ) -> tuple[dict[str, bytes], list[tuple[Path, str]]]:
        original = plan.chapters[0].sha256
        plan.chapters[0].sha256 = expected
        with pytest.raises(EPUBError) as failure:
            publication_resources(plan, reader)
        assert failure.value.code == "STALE_SOURCE"
        assert failure.value.details == {"expected": expected, "actual": original}
        raise failure.value

    monkeypatch.setattr("epubkit.draft.snapshot.publication_resources", stale_snapshot)
    with pytest.raises(EPUBError, match="Chapter source digest differs"):
        query_draft(
            DraftQuery(operation="draft.query", source=str(source), kind="references")
        )
    assert path_digest(source) == before


@pytest.mark.parametrize("populated", [False, True])
def test_draft_reference_empty_contract(tmp_path: Path, populated: bool) -> None:
    source = new_draft(tmp_path)
    if populated:
        edit_draft(
            DraftEdit(
                operation="draft.edit",
                source=str(source),
                expected_revision=0,
                operations=[chapter(tmp_path, "first")],
            )
        )
    before = path_digest(source)
    request = DraftQuery(
        operation="draft.query",
        source=str(source),
        kind="references",
        resource="EPUB/images/absent.png",
        offset=100,
    )
    result = query_draft(request)
    assert result["references"] == []
    assert result["next_offset"] is None
    assert "issues" in result
    assert result["total"] == 0
    assert result["coverage_complete"] is populated
    assert result["revision"] == int(populated)
    assert path_digest(source) == before


def test_backup_digest_binds_published_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = new_draft(tmp_path)
    output = tmp_path / "backup.epubkit"
    original_link = os.link
    checksums = []

    def link(source: Path, destination: Path, *, follow_symlinks: bool) -> None:
        checksums.append(path_digest(source))
        original_link(source, destination, follow_symlinks=follow_symlinks)
        if destination == output:
            replacement = tmp_path / "replacement"
            replacement.write_bytes(b"concurrent replacement")
            replacement.replace(output)

    monkeypatch.setattr("epubkit.draft.store.os.link", link)
    result = backup_draft(
        DraftBackup(
            operation="draft.backup",
            source=str(path),
            output=str(output),
            expected_revision=0,
        )
    )
    assert result["sha256"] == checksums[0]
    assert result["sha256"] != path_digest(output)
