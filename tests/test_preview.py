import json
import os
import stat
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest
from typer.testing import CliRunner

from epubkit.book.archive import path_digest
from epubkit.cli import app
from epubkit.engine import inspect_book
from epubkit.models import (
    CreateChapter,
    CreateRequest,
    EditRequest,
    EditResult,
    EPUBError,
    MetadataReplace,
    PackageAttribute,
    PreviewAction,
    PreviewInfo,
    PreviewPrepare,
    PreviewRecover,
)
from epubkit.models.query import QueryOptions
from epubkit.preview import action, recover
from epubkit.publication.build import create
from epubkit.transaction import execute


def make_plan(tmp_path: Path) -> EditRequest:
    path = tmp_path / "source.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr(
            "META-INF/container.xml",
            '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="book.opf"/></rootfiles></container>',
        )
        archive.writestr(
            "book.opf",
            '<package xmlns="http://www.idpf.org/2007/opf" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0">'
            '<metadata><dc:title>Old</dc:title><meta property="dcterms:modified">2026-01-01T00:00:00Z</meta></metadata><manifest/><spine/></package>',
        )
    return EditRequest(
        source=str(path),
        output=str(tmp_path / "result.epub"),
        source_sha256=path_digest(path),
        operations=[MetadataReplace(field="title", expected="Old", value="New")],
    )


def prepared(plan: EditRequest) -> PreviewInfo:
    result = execute(plan, prepare=True)
    assert result.changed and not result.validated and result.preview is not None
    assert not Path(plan.output).exists()
    assert inspect_book(Path(result.preview.candidate)).metadata["title"] == ["New"]
    return result.preview


def approval(
    output: str, preview: PreviewInfo, *, abort: bool = False
) -> PreviewAction:
    return PreviewAction(
        operation="transaction.abort" if abort else "transaction.commit",
        output=output,
        token=preview.token,
        manifest_sha256=preview.manifest_sha256,
    )


def test_commit_same_candidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    calls = []

    def validate(candidate: Path) -> tuple[bool, dict[str, object]]:
        calls.append(path_digest(candidate))
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validate)
    preview = prepared(plan)
    assert not calls
    assert path_digest(Path(preview.candidate)) == preview.candidate_sha256
    result = action(approval(plan.output, preview))
    assert result.validated and calls == [preview.candidate_sha256]
    assert path_digest(Path(plan.output)) == preview.candidate_sha256
    assert path_digest(Path(plan.source)) == plan.source_sha256
    assert not Path(preview.candidate).parent.exists()
    with pytest.raises(FileNotFoundError):
        action(approval(plan.output, preview))


def test_abort(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    result = action(approval(plan.output, preview, abort=True))
    assert not result.changed and not result.validated
    assert not Path(plan.output).exists()
    assert not Path(preview.candidate).parent.exists()


def test_stale_manifest(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    request = approval(plan.output, preview).model_copy(
        update={"manifest_sha256": "0" * 64}
    )
    with pytest.raises(EPUBError, match="manifest digest"):
        action(request)
    assert Path(preview.candidate).exists()
    action(approval(plan.output, preview, abort=True))


@pytest.mark.parametrize("target", ["source", "candidate"])
def test_changed_bytes(tmp_path: Path, target: str) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    path = Path(plan.source if target == "source" else preview.candidate)
    path.write_bytes(path.read_bytes() + b"changed")
    with pytest.raises(EPUBError, match="changed after preparation|approved preview"):
        action(approval(plan.output, preview))
    assert not Path(plan.output).exists()
    assert not Path(preview.candidate).parent.exists()


def test_expired(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    monkeypatch.setattr("epubkit.preview.time", lambda: preview.expires_at + 1)
    with pytest.raises(EPUBError, match="expired"):
        action(approval(plan.output, preview))
    assert not Path(plan.output).exists()
    assert not Path(preview.candidate).parent.exists()


def test_failed_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (False, {"messages": []})
    )
    with pytest.raises(EPUBError, match="did not pass"):
        action(approval(plan.output, preview))
    assert not Path(plan.output).exists()
    assert not Path(preview.candidate).parent.exists()


def test_output_collision(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    output = Path(plan.output)
    output.write_bytes(b"existing")
    with pytest.raises(EPUBError, match="new file"):
        action(approval(plan.output, preview))
    assert output.read_bytes() == b"existing"
    assert not Path(preview.candidate).parent.exists()


def test_noop_prepare(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    plan.operations = [MetadataReplace(field="title", expected="Old", value="Old")]
    result = execute(plan, prepare=True)
    assert result.preview is None and not result.changed
    assert not list(tmp_path.glob(".epubkit-preview-*"))


def create_plan(tmp_path: Path) -> CreateRequest:
    source = tmp_path / "chapter.txt"
    source.write_text("Chapter text", encoding="utf-8")
    return CreateRequest(
        operation="publication.create",
        output=str(tmp_path / "new.epub"),
        title="Book",
        language="en",
        chapters=[
            CreateChapter(
                title="Chapter",
                source=str(source),
                sha256=path_digest(source),
                format="txt",
            )
        ],
    )


@pytest.mark.epubcheck
def test_create_preview_with_epubcheck(tmp_path: Path) -> None:
    plan = create_plan(tmp_path)
    result = create(plan, prepare=True)
    assert result.preview is not None and not result.validated
    assert not Path(plan.output).exists()
    committed = action(approval(plan.output, result.preview))
    assert committed.validated
    assert path_digest(Path(plan.output)) == result.preview.candidate_sha256


def test_cli_preview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    path = tmp_path / "request.json"
    path.write_text(
        PreviewPrepare(operation="transaction.prepare", plan=plan).model_dump_json()
    )
    runner = CliRunner()
    response = runner.invoke(app, ["execute", str(path)])
    assert response.exit_code == 0, response.output
    result = EditResult.model_validate_json(response.output)
    assert result.preview is not None
    path.write_text(approval(plan.output, result.preview).model_dump_json())
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    response = runner.invoke(app, ["execute", str(path)])
    assert response.exit_code == 0, response.output
    assert json.loads(response.output)["validated"]


def test_candidate_changes_during_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)

    def validate(candidate: Path) -> tuple[bool, dict[str, object]]:
        candidate.write_bytes(candidate.read_bytes() + b"changed")
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validate)
    with pytest.raises(EPUBError, match="Candidate changed before publication"):
        action(approval(plan.output, preview))
    assert not Path(plan.output).exists()
    assert not Path(preview.candidate).parent.exists()


def test_source_symlink_retargeted(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    alias = tmp_path / "alias.epub"
    alias.symlink_to(plan.source)
    plan.source = str(alias)
    preview = prepared(plan)
    other = tmp_path / "other.epub"
    other.write_bytes(Path(alias).read_bytes() + b"changed")
    alias.unlink()
    alias.symlink_to(other)
    with pytest.raises(EPUBError, match="changed after preparation"):
        action(approval(plan.output, preview))
    assert not Path(plan.output).exists()
    assert not Path(preview.candidate).parent.exists()


def test_output_created_during_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)

    def validate(candidate: Path) -> tuple[bool, dict[str, object]]:
        Path(plan.output).write_bytes(b"other process")
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validate)
    with pytest.raises(EPUBError, match="already exists"):
        action(approval(plan.output, preview))
    assert Path(plan.output).read_bytes() == b"other process"
    assert not Path(preview.candidate).parent.exists()


def test_commit_cleanup_failure_reports_published(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )

    def fail_cleanup(directory: Path) -> None:
        raise OSError("Cleanup failure")

    monkeypatch.setattr("epubkit.preview.cleanup", fail_cleanup)
    result = action(approval(plan.output, preview))
    assert result.validated and result.cleanup_issue is not None
    assert path_digest(Path(plan.output)) == preview.candidate_sha256


def test_failed_commit_preserves_original_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (False, {"messages": []})
    )

    def fail_cleanup(directory: Path) -> None:
        raise OSError("Cleanup failure")

    monkeypatch.setattr("epubkit.preview.cleanup", fail_cleanup)
    with pytest.raises(EPUBError, match="did not pass") as error:
        action(approval(plan.output, preview))
    assert any(
        "cleanup incomplete" in note for note in getattr(error.value, "__notes__", [])
    )
    assert not Path(plan.output).exists()


def test_prune_only_expired(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    prune = approval(plan.output, preview).model_copy(
        update={"operation": "transaction.prune"}
    )
    with pytest.raises(EPUBError, match="unexpired"):
        action(prune)
    monkeypatch.setattr("epubkit.preview.time", lambda: preview.expires_at + 1)
    assert not action(prune).published
    assert not Path(preview.candidate).parent.exists()


def test_recover_published(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    monkeypatch.setattr(
        "epubkit.preview.validate", lambda path: (True, {"messages": []})
    )
    assert action(approval(plan.output, preview)).published
    result = recover(
        PreviewRecover(
            operation="transaction.recover",
            output=plan.output,
            candidate_sha256=preview.candidate_sha256,
        )
    )
    assert result.validated and result.published


def test_overwrite_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    plan.output = plan.source
    plan.overwrite_source = True
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    result = execute(plan)
    assert result.published and result.validated
    assert inspect_book(Path(plan.source)).metadata["title"] == ["New"]


def test_overwrite_preview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = make_plan(tmp_path)
    plan.output = plan.source
    plan.overwrite_source = True
    result = execute(plan, prepare=True)
    assert result.preview is not None and not result.published
    assert path_digest(Path(plan.source)) == plan.source_sha256
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    committed = action(approval(plan.output, result.preview))
    assert (
        committed.published
        and path_digest(Path(plan.source)) == result.preview.candidate_sha256
    )


def test_overwrite_requires_source_identity(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    Path(plan.output).write_bytes(Path(plan.source).read_bytes())
    plan.overwrite_source = True
    with pytest.raises(EPUBError, match="original source path"):
        execute(plan)


def test_overwrite_rejects_stale_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    plan.output = plan.source
    plan.overwrite_source = True

    def validator(path: Path) -> tuple[bool, dict[str, object]]:
        Path(plan.source).write_bytes(b"other writer")
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validator)
    with pytest.raises(EPUBError, match="Source changed"):
        execute(plan)
    assert Path(plan.source).read_bytes() == b"other writer"


def test_recover_rejects_wrong_hash(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    with pytest.raises(EPUBError, match="does not match"):
        recover(
            PreviewRecover(
                operation="transaction.recover",
                output=plan.source,
                candidate_sha256="0" * 64,
            )
        )


def test_directory_sync_failure_preserves_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    original = os.fsync

    def fsync(fd: int) -> None:
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("Directory sync failed")
        original(fd)

    monkeypatch.setattr("epubkit.publication.atomic.os.fsync", fsync)
    result = execute(plan)
    assert result.published and result.validated
    assert result.validation is not None and "durability_issue" in result.validation
    assert result.output_sha256 == path_digest(Path(plan.output))


def test_locked_preview_cannot_be_pruned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    preview = prepared(plan)
    monkeypatch.setattr("epubkit.preview.time", lambda: preview.expires_at + 1)
    prune = approval(plan.output, preview).model_copy(
        update={"operation": "transaction.prune"}
    )
    with (Path(preview.candidate).parent / "manifest.json").open("rb") as stream:
        flock(stream.fileno(), LOCK_EX | LOCK_NB)
        with pytest.raises(EPUBError, match="Another process"):
            action(prune)
        assert Path(preview.candidate).exists()
    assert not action(prune).published


def test_overwrite_locked_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = make_plan(tmp_path)
    plan.output = plan.source
    plan.overwrite_source = True
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    with Path(plan.source).open("rb") as stream:
        flock(stream.fileno(), LOCK_EX | LOCK_NB)
        with pytest.raises(EPUBError, match="locked"):
            execute(plan)
    assert path_digest(Path(plan.source)) == plan.source_sha256


def test_staged_query_binds_dependent_package_edit(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    result = execute(
        plan,
        prepare=True,
        staged_queries=[QueryOptions(kind="package", path=[])],
    )
    assert result.preview is not None and result.staged_results is not None
    root = result.staged_results[0].nodes[0]
    assert root.path == [] and root.markup is not None
    assert "New" in root.markup
    assert "2026-01-01T00:00:00Z" in root.markup
    action(approval(plan.output, result.preview, abort=True))
    plan.operations.append(
        PackageAttribute(
            operation="package.attribute",
            path=root.path,
            expected_sha256=root.sha256,
            name="dir",
            expected=None,
            value="ltr",
        )
    )
    revised = execute(plan, prepare=True)
    assert revised.preview is not None
    assert len(revised.changes) >= 2
    action(approval(plan.output, revised.preview, abort=True))
    assert path_digest(Path(plan.source)) == plan.source_sha256
    assert not Path(plan.output).exists()


def test_invalid_staged_query_leaves_no_preview(tmp_path: Path) -> None:
    plan = make_plan(tmp_path)
    with pytest.raises(EPUBError) as failure:
        execute(
            plan,
            prepare=True,
            staged_queries=[QueryOptions(kind="nodes")],
        )
    assert failure.value.details == {"query_index": 0}
    assert not list(tmp_path.glob(".epubkit-preview-*"))
    assert not Path(plan.output).exists()
    assert path_digest(Path(plan.source)) == plan.source_sha256
