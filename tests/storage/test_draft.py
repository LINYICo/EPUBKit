import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Literal
from unittest.mock import Mock
from zipfile import ZipFile

import pytest
from PIL import Image
from pydantic import ValidationError
from typer.testing import CliRunner

from epubkit.book import package as opf
from epubkit.book.archive import path_digest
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
    store,
    undo_draft,
    workspace,
)
from epubkit.models import (
    AttributeEdit,
    ChapterMerge,
    ChapterSplit,
    CreateChapter,
    CreateCover,
    CreateImage,
    CreateMetadata,
    CreateStylesheet,
    EditResult,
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
from epubkit.tools.content import document
from tests.plans import draft_plan, draft_query, replace_match, run_draft


def test_draft_page_bounds(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    assert draft_query(source, "history", offset=2**63 - 1)["next_offset"] is None
    with pytest.raises(ValidationError, match="offset"):
        draft_query(source, "history", offset=2**63)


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


def publish(source: Path, revision: int, output: Path, *, prepare: bool = False) -> EditResult:
    return publish_draft(
        DraftPublish(
            operation="draft.publish",
            source=str(source),
            expected_revision=revision,
            output=str(output),
            prepare=prepare,
        )
    )


def backup_to(source: Path, revision: int, output: Path) -> dict[str, object]:
    return backup_draft(
        DraftBackup(
            operation="draft.backup",
            source=str(source),
            expected_revision=revision,
            output=str(output),
        )
    )


def set_title(title: str) -> DraftMetadataSet:
    return DraftMetadataSet(
        operation="draft.metadata_set", metadata=DraftMetadata(title=title, language="en")
    )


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


def stylesheet(tmp_path: Path, name: str = "style.css") -> DraftAssetPut:
    css = tmp_path / name
    css.write_text("p { color: red; }", encoding="utf-8")
    return DraftAssetPut(
        operation="draft.asset_put",
        asset=CreateStylesheet(source=str(css), sha256=path_digest(css), filename=name),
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
    result = run_draft(
        path,
        0,
        first,
        second,
        DraftReorder(operation="draft.reorder", order=["second", "first"]),
        DraftAssetPut(
            operation="draft.asset_put",
            asset=CreateImage(source=str(image), sha256=path_digest(image), filename="cover.png"),
        ),
        stylesheet(tmp_path),
        DraftCoverSet(
            operation="draft.cover_set",
            cover=CreateCover(
                filename="cover.png",
                title="Cover",
                alt="Cover art",
                viewport=Viewport(width=600, height=800) if fixed else None,
            ),
        ),
    )
    assert result["revision"] == 1
    assert draft_query(path, "integrity")["accepted"]
    first_path = Path(first.chapter.source)
    first_path.unlink()
    Path(second.chapter.source).unlink()
    image.unlink()
    (tmp_path / "style.css").unlink()
    summary = draft_query(path)
    assert summary["revision"] == 1 and summary["chapter_count"] == 2
    rows = draft_query(path, "chapters", limit=1)
    assert rows["next_offset"] == 1
    text = draft_query(path, "text", resource="EPUB/text/first.xhtml")
    assert "Text 猫" in str(text["text"])
    before = path_digest(path)
    output = tmp_path / "book.epub"
    result = publish(path, 1, output)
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
        run_draft(path, 0, first, DraftReorder(operation="draft.reorder", order=["missing"]))
    assert path_digest(path) == before
    summary = draft_query(path)
    assert summary["revision"] == 0 and summary["chapter_count"] == 0
    run_draft(path, 0, first)
    with pytest.raises(EPUBError) as error:
        run_draft(path, 0, set_title("Stale"))
    assert error.value.code == "STALE_DRAFT"
    assert error.value.details is not None
    assert error.value.details["recovery"] == {
        "action": "review_and_requery",
        "source_kind": "draft",
        "query": {"kind": "summary"},
    }
    assert draft_query(path)["revision"] == 1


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
    run_draft(
        path,
        0,
        first,
        DraftMetadataSet(
            operation="draft.metadata_set",
            metadata=DraftMetadata(
                title="Book",
                language="en",
                extra=[
                    CreateMetadata(field="schema:accessMode", value="textual"),
                    CreateMetadata(
                        field="schema:accessibilityFeature", value="structuralNavigation"
                    ),
                    CreateMetadata(field="schema:accessibilityHazard", value="none"),
                ],
            ),
        ),
    )
    before = path_digest(path)
    output = tmp_path / "book.epub"
    result = publish(path, 1, output)
    assert result.validated and path_digest(path) == before
    with ZipFile(output) as archive:
        assert b'schema:accessMode">textual' in archive.read("EPUB/book.opf")
        assert b'href="https://example.com"' in archive.read("EPUB/text/first.xhtml")


@pytest.mark.parametrize("kind", ["chapters", "resources"])
def test_draft_inventory_resource_filter(
    tmp_path: Path, kind: Literal["chapters", "resources"]
) -> None:
    path = new_draft(tmp_path)
    run_draft(path, 0, chapter(tmp_path, "first"), chapter(tmp_path, "second"))
    resource = "EPUB/text/second.xhtml"
    original = path_digest(path)
    result = draft_query(path, kind, resource=resource, limit=1)
    rows = result[kind]
    assert isinstance(rows, list) and len(rows) == 1
    assert rows[0]["resource" if kind == "chapters" else "path"] == resource
    assert result["revision"] == 1 and result["next_offset"] is None
    for target, offset in (("absent.xhtml", 0), (resource, 1)):
        empty = draft_query(path, kind, resource=target, offset=offset)
        assert empty[kind] == [] and empty["next_offset"] is None
    assert path_digest(path) == original


@pytest.mark.parametrize("missing", [True, False])
def test_draft_chapter_filename_required_before_edit(tmp_path: Path, missing: bool) -> None:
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


def test_stale_asset_rolls_back_prefix(tmp_path: Path) -> None:
    path = new_draft(tmp_path)
    asset = stylesheet(tmp_path)
    before = path_digest(path)
    with pytest.raises(EPUBError) as error:
        run_draft(path, 0, asset, asset)
    assert error.value.code == "STALE_TARGET" and error.value.details
    assert error.value.details["recovery"] == {
        "action": "review_and_requery",
        "source_kind": "draft",
        "prefix_count": 1,
        "query": {"kind": "resources"},
    }
    assert path_digest(path) == before


def test_stale_chapter_recovery_reports_committed_digest(tmp_path: Path) -> None:
    path = new_draft(tmp_path)
    first = chapter(tmp_path, "first")
    run_draft(path, 0, first)
    chapters = draft_query(path, "chapters")
    rows = chapters["chapters"]
    assert isinstance(rows, list)
    before = path_digest(path)
    with pytest.raises(EPUBError) as error:
        run_draft(path, 1, first)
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
        publish(path, 0, output)
    assert not output.exists() and path_digest(path) == before


def test_native_draft_edits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = new_draft(tmp_path)
    run_draft(path, 0, chapter(tmp_path, "first"), stylesheet(tmp_path))

    def native(request: QueryRequest) -> dict[str, object]:
        return draft_query(path, "native", native=request)

    matches = native(
        QueryRequest(
            source=str(path), kind="content", resource="EPUB/text/first.xhtml", text="Text"
        )
    )
    empty = DraftQuery(
        operation="draft.query",
        source=str(path),
        kind="native",
        native=QueryRequest(
            source=str(path), resource="EPUB/text/first.xhtml", text="no such text"
        ),
    )
    expected_empty = {"revision": 1, "matches": [], "issues": [], "next_offset": None}
    assert query_draft(empty) == expected_empty
    request_file = tmp_path / "query.json"
    request_file.write_text(empty.model_dump_json(), encoding="utf-8")
    for flags in ([], ["--compact"]):
        response = CliRunner().invoke(app, ["query", str(request_file), *flags])
        assert response.exit_code == 0
        assert json.loads(response.stdout) == expected_empty
    nodes = QueryRequest(source=str(path), resource="EPUB/text/first.xhtml", kind="nodes", limit=1)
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
    assert styles == {"revision": 1, "style_inventory": [], "issues": [], "next_offset": None}
    rules = native(QueryRequest(source=str(path), kind="rules", resource="EPUB/styles/style.css"))
    match = QueryResult.model_validate({"matches": matches["matches"]}).matches[0]
    checksum = QueryResult.model_validate(
        {"stylesheet_sha256": rules["stylesheet_sha256"]}
    ).stylesheet_sha256
    assert checksum is not None
    inventory = native(
        QueryRequest(
            source=str(path), kind="style_inventory", resource="EPUB/styles/style.css", selector="p"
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
    heading = QueryResult.model_validate(
        {"nodes": native(nodes.model_copy(update={"path": [2, 1]}))["nodes"]}
    ).nodes[0]
    operations: list[DraftOperation] = [
        replace_match(match, "Edited"),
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
        AttributeEdit(
            operation="content.attribute",
            resource=heading.resource,
            path=heading.path,
            expected_sha256=heading.sha256,
            name="title",
            expected=None,
            value="Heading",
        ),
        RuleEdit(
            operation="style.rule_replace",
            resource="EPUB/styles/style.css",
            expected_sha256=checksum,
            index=0,
            css="p { color: blue; }",
        ),
    ]
    before = path_digest(path)
    with pytest.raises(EPUBError) as failure:
        run_draft(path, 1, operations[0], operations[2], operations[1])
    assert failure.value.code == "INVALID_BINDING"
    assert failure.value.details and failure.value.details["operation_index"] == 2
    assert path_digest(path) == before
    write = Mock(wraps=store.update_resource)
    monkeypatch.setattr(store, "update_resource", write)
    parse = Mock(wraps=document.parse_document)
    monkeypatch.setattr(document, "parse_document", parse)
    run_draft(path, 1, *operations)
    assert parse.call_count == 1
    assert write.call_count == 2
    markup = str(draft_query(path, "text", resource=heading.resource)["text"])
    assert "Edited Again" in markup and 'title="Heading"' in markup
    assert "blue" in str(draft_query(path, "text", resource="EPUB/styles/style.css")["text"])
    before = path_digest(path)
    with pytest.raises(EPUBError, match="Text slot digest"):
        run_draft(path, 2, *operations)
    assert path_digest(path) == before


def test_deferred_text_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"))
    resource = "EPUB/text/first.xhtml"
    result = draft_query(
        source, "native", native=QueryRequest(source=str(source), resource=resource, text="Text")
    )
    match = QueryResult.model_validate({"matches": result["matches"]}).matches[0]
    first = replace_match(match, "Edit")
    ops = [first]
    for index, value in enumerate(("A&B", "猫", "猫")):
        ops.append(
            TextReplace.model_validate(
                {
                    **first.model_dump(),
                    "expected": ops[-1].value,
                    "value": value,
                    "slot_sha256": {"operation_index": index},
                }
            )
        )
    before = path_digest(source)
    with closing(sqlite3.connect(source)) as connection:
        size = connection.execute("SELECT sum(length(data)) FROM resources").fetchone()[0]
    with monkeypatch.context() as limits:
        limits.setattr(store, "MAX_DRAFT_BYTES", size + 2)
        with pytest.raises(EPUBError, match="size exceeds") as error:
            run_draft(source, 1, *ops)
        assert error.value.details and error.value.details["operation_index"] == 1
    assert path_digest(source) == before
    serialize = Mock(wraps=opf.xml_bytes)
    monkeypatch.setattr(opf, "xml_bytes", serialize)
    run_draft(source, 1, *ops)
    assert serialize.call_count == 2
    assert "猫 猫" in str(draft_query(source, "text", resource=resource)["text"])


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
    sheet = stylesheet(tmp_path, "a.css")
    digest = sheet.asset.sha256
    resource = "EPUB/styles/a.css"
    run_draft(
        source,
        0,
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
        sheet,
    )
    query = DraftQuery(
        operation="draft.query", source=str(source), kind="references", resource=resource
    )

    with monkeypatch.context() as guard:
        guard.setattr("tempfile.TemporaryFile", no_materialization)
        guard.setattr(Path, "write_bytes", no_materialization)
        refs = query_draft(query)
    assert resource in str(refs["references"])
    run_draft(
        source,
        1,
        DraftAssetRemove(operation="draft.asset_remove", resource=resource, expected_sha256=digest),
    )
    refs = query_draft(query)
    assert refs["revision"] == 2 and refs["issues"]
    output = tmp_path / "invalid.epub"
    with pytest.raises(EPUBError, match="unresolved references"):
        publish(source, 2, output)
    assert not output.exists()


def test_draft_backup_restore_and_integrity(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"))
    backup = tmp_path / "backup.epubkit"
    restored = tmp_path / "restored.epubkit"
    before = path_digest(source)
    result = backup_to(source, 1, backup)
    assert result["sha256"] == path_digest(backup)
    assert path_digest(source) == before
    backup_draft(
        DraftBackup(
            operation="draft.restore", source=str(backup), expected_revision=1, output=str(restored)
        )
    )
    assert draft_query(restored, "integrity")["accepted"]
    run_draft(restored, 1, set_title("Restored"))
    assert path_digest(source) == before
    assert path_digest(backup) == result["sha256"]
    with closing(sqlite3.connect(restored, autocommit=True)) as connection:
        connection.execute("UPDATE resources SET data=?", (b"corrupt",))

    with pytest.raises(EPUBError, match="Resource digest mismatch"):
        draft_query(restored, "integrity")
    rejected = tmp_path / "rejected.epubkit"
    with pytest.raises(EPUBError, match="Resource digest mismatch"):
        backup_to(restored, 2, rejected)
    assert not rejected.exists()


@pytest.mark.parametrize("stale", [False, True])
def test_draft_preview(tmp_path: Path, accept_candidate: None, stale: bool) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"))
    output = tmp_path / "approved.epub"
    with pytest.MonkeyPatch.context() as guard:
        guard.setattr(Path, "write_bytes", no_materialization)
        result = publish(source, 1, output, prepare=True)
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
        run_draft(source, 1, set_title("Changed"))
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
    with closing(sqlite3.connect(source, autocommit=True)) as connection:
        connection.execute("PRAGMA user_version=999")

    with pytest.raises(EPUBError, match="Unsupported draft identity or schema"):
        draft_query(source)


@pytest.mark.parametrize(("disk_fallback", "count"), [(False, 50), (True, 1)])
def test_draft_split_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, disk_fallback: bool, count: int
) -> None:
    source = new_draft(tmp_path)
    order = ["first", *(f"extra-{i}" for i in range(1, count))]
    text = "Synthetic chapter 猫.\n" * 1000
    run_draft(source, 0, *(chapter(tmp_path, name, text=text) for name in order))

    from epubkit.publication import build

    imported = Mock(wraps=build.import_chapter)
    monkeypatch.setattr(build, "import_chapter", imported)
    temporary = Mock(wraps=tempfile.TemporaryFile)
    monkeypatch.setattr(tempfile, "TemporaryFile", temporary)
    if disk_fallback:
        monkeypatch.setattr("epubkit.draft.snapshot.SNAPSHOT_MEMORY", 1)
    monkeypatch.setattr(Path, "write_bytes", no_materialization)
    resource = "EPUB/text/first.xhtml"
    second = "EPUB/text/second.xhtml"

    def digest(path: str) -> str:
        result = draft_query(source, "text", resource=path)
        return str(result["sha256"])

    run_draft(
        source,
        1,
        ChapterSplit(
            operation="chapter.split",
            resource=resource,
            expected_sha256=digest(resource),
            expected_order=order,
            boundary=500,
            destination=second,
            id="second",
            title="Second",
        ),
    )
    summary = draft_query(source)
    assert summary["chapter_count"] == count + 1
    assert imported.call_count == count + 2
    imported.reset_mock()
    run_draft(
        source,
        2,
        ChapterMerge(
            operation="chapter.merge",
            resource=resource,
            expected_sha256=digest(resource),
            following=second,
            following_sha256=digest(second),
            expected_order=["first", "second", *order[1:]],
        ),
    )
    summary = draft_query(source)
    assert summary["chapter_count"] == count and summary["revision"] == 3
    assert temporary.call_count == (4 if disk_fallback else 0)
    assert imported.call_count == count + 2


def test_draft_move_between_chapters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = new_draft(tmp_path)
    first = chapter(tmp_path, "first")
    second = chapter(tmp_path, "second")
    run_draft(source, 0, first, second)

    monkeypatch.setattr("tempfile.TemporaryFile", no_materialization)
    monkeypatch.setattr(Path, "write_bytes", no_materialization)

    def nodes(resource: str, xpath: str) -> QueryResult:
        result = draft_query(
            source,
            "native",
            native=QueryRequest(source=str(source), kind="nodes", resource=resource, xpath=xpath),
        )
        return QueryResult.model_validate({"nodes": result.get("nodes", [])})

    first_resource = "EPUB/text/first.xhtml"
    second_resource = "EPUB/text/second.xhtml"
    target = nodes(first_resource, "//h:p").nodes[0]
    parent = nodes(second_resource, "//h:body").nodes[0]
    run_draft(
        source,
        1,
        NodeMoveBetween(
            operation="content.node_move_between",
            resource=first_resource,
            destination=second_resource,
            path=target.path,
            expected_sha256=target.sha256,
            parent_path=parent.path,
            parent_sha256=parent.sha256,
            position=0,
        ),
    )
    assert not nodes(first_resource, "//h:p").nodes
    assert len(nodes(second_resource, "//h:p").nodes) == 2


@pytest.mark.parametrize("size", [5_000_000, 10_000_000, 20_000_000])
def test_interrupted_draft_recovery(tmp_path: Path, size: int) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"))
    before = draft_query(source)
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
        [sys.executable, "-c", code, str(source), str(size)], check=False, timeout=30
    )
    assert result.returncode == 17
    journal = source.with_name(source.name + "-journal")
    assert journal.exists()
    interrupted = path_digest(source)
    journal_digest = path_digest(journal)
    with pytest.raises(EPUBError) as error:
        draft_query(source)
    assert error.value.code == "DRAFT_RECOVERY_REQUIRED"
    assert path_digest(source) == interrupted
    assert path_digest(journal) == journal_digest
    recovered = recover_draft(
        DraftRecover(operation="draft.recover", source=str(source), expected_revision=1)
    )
    assert recovered["accepted"] and recovered["revision"] == 1
    assert draft_query(source) == before
    assert not journal.exists()
    assert draft_query(source, "integrity")["accepted"]
    run_draft(source, 1, set_title("Continued"))
    assert draft_query(source)["revision"] == 2


def test_checkpoint_undo_preserves_history(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"))
    checkpoint = tmp_path / "saved.epubkit"
    backup_to(source, 1, checkpoint)
    checksum = path_digest(checkpoint)
    run_draft(source, 1, chapter(tmp_path, "second"), set_title("Changed"))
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
    summary = draft_query(source)
    assert summary["chapter_count"] == 1
    assert (
        summary["metadata"]
        == DraftMetadata(title="Book", language="en", creators=["Author"]).model_dump()
    )
    history = draft_query(source, "history")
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
    run_draft(path, 0, first)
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
            asset=CreateStylesheet(source=str(source), sha256=expected, filename="style.css"),
        )
    request = draft_plan(path, 1, chapter(tmp_path, "second"), invalid)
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
    summary = draft_query(path, "summary")
    assert summary["revision"] == 1


def test_failed_snapshot_releases_temporary_storage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"), chapter(tmp_path, "second"))
    with closing(sqlite3.connect(source, autocommit=True)) as connection:
        connection.execute(
            "UPDATE resources SET data=? WHERE path=?", (b"corrupt", "EPUB/text/second.xhtml")
        )
    before = path_digest(source)
    with tempfile.TemporaryFile() as scratch:
        monkeypatch.setattr("epubkit.draft.snapshot.SNAPSHOT_MEMORY", 1)
        monkeypatch.setattr(tempfile, "TemporaryFile", lambda *a, **kw: scratch)
        with pytest.raises(EPUBError, match="Resource digest mismatch"):
            draft_query(source, "references")
        assert scratch.closed
    output = tmp_path / "rejected.epub"
    with pytest.raises(EPUBError, match="Resource digest mismatch"):
        publish(source, 1, output)
    assert not output.exists() and not list(tmp_path.glob(".epubkit-*"))
    assert path_digest(source) == before


def test_snapshot_hashes_resource_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"))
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
    result = draft_query(source, "references")
    assert result["coverage_complete"]
    assert len(calls) == 1


def test_snapshot_input_digest_diagnostics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = new_draft(tmp_path)
    run_draft(source, 0, chapter(tmp_path, "first"))
    before = path_digest(source)
    expected = "0" * 64

    from epubkit.draft import snapshot

    original = snapshot.snapshot_plan
    plan_digest = draft_query(source, "text", resource="EPUB/text/first.xhtml")["sha256"]

    def stale_snapshot(*args, **kwargs):
        plan = original(*args, **kwargs)
        plan.chapters[0].sha256 = expected
        return plan

    monkeypatch.setattr(snapshot, "snapshot_plan", stale_snapshot)
    with pytest.raises(EPUBError, match="Chapter source digest differs") as failure:
        draft_query(source, "references")
    assert failure.value.code == "STALE_SOURCE"
    assert failure.value.details == {"expected": expected, "actual": plan_digest}
    assert path_digest(source) == before


@pytest.mark.parametrize("populated", [False, True])
def test_draft_reference_empty_contract(tmp_path: Path, populated: bool) -> None:
    source = new_draft(tmp_path)
    if populated:
        run_draft(source, 0, chapter(tmp_path, "first"))
    before = path_digest(source)
    result = draft_query(source, "references", resource="EPUB/images/absent.png", offset=100)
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
    result = backup_to(path, 0, output)
    assert result["sha256"] == checksums[0]
    assert result["sha256"] != path_digest(output)


def test_invalid_history_json_is_rejected(tmp_path: Path) -> None:
    source = new_draft(tmp_path)
    with workspace(str(source), write=True) as db:
        db.execute("UPDATE revisions SET operations=?", ("[NaN]",))
    with pytest.raises(ValueError, match="Nonfinite"):
        draft_query(source, "history")


def test_fixed_xhtml_parsed_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from epubkit.book.package import etree

    path = new_draft(tmp_path, fixed=True)
    markup = '<html xmlns="http://www.w3.org/1999/xhtml"><head/><body><p>猫</p></body></html>'
    put = chapter(tmp_path, "first", fixed=True, text=markup)
    put.chapter.format = "xhtml"
    parse = Mock(wraps=etree.parse)
    monkeypatch.setattr(etree, "parse", parse)
    run_draft(path, 0, put)
    assert parse.call_count == 1
    text = str(draft_query(path, "text", resource="EPUB/text/first.xhtml")["text"])
    assert 'content="width=600, height=800"' in text and "<p>猫</p>" in text


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE chapters SET position=0",
        "DELETE FROM chapters",
        "UPDATE resources SET media_type='text/css'",
        "UPDATE resources SET path_key=path || 'x'",
    ],
)
def test_integrity_rejects_mismatched_chapters(tmp_path: Path, sql: str) -> None:
    path = new_draft(tmp_path)
    run_draft(path, 0, chapter(tmp_path, "one"), chapter(tmp_path, "two"))
    with workspace(str(path), write=True) as db:
        db.execute(sql)
    before = path_digest(path)
    with pytest.raises(EPUBError) as error:
        draft_query(path, "integrity")
    assert error.value.code == "INVALID_DRAFT" and path_digest(path) == before


def test_resource_read_rejects_corrupt_path_key(tmp_path: Path) -> None:
    path = new_draft(tmp_path)
    run_draft(path, 0, chapter(tmp_path, "first"))
    with workspace(str(path), write=True) as db:
        db.execute("UPDATE resources SET path_key='wrong'")
    with pytest.raises(EPUBError, match="Invalid resource path key"):
        draft_query(path, "text", resource="EPUB/text/first.xhtml")
