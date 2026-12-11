import runpy
import subprocess
from pathlib import Path

import pytest

from epubkit.book.archive import path_digest
from epubkit.engine import query_book
from epubkit.models import (
    EditRequest,
    QueryRequest,
    ResourceRename,
    RuleEdit,
    TextReplace,
)
from epubkit.transaction import execute

HARNESS = Path(__file__).resolve().parents[1] / "benchmarks" / "agent_ablation.py"


@pytest.mark.parametrize("task", ["text-style", "resource-move"])
def test_ablation_artifact_probes(tmp_path: Path, task: str) -> None:
    harness = runpy.run_path(str(HARNESS))
    write_book = harness["write_book"]
    source = tmp_path / "book.epub"
    result = tmp_path / "result.epub"
    write_book(source, harness["members"]())
    original = path_digest(source)
    expected = harness["expected_members"](task)
    write_book(result, expected)
    assert harness["artifact_matches"](result, task)
    expected["EPUB/nav.xhtml"] += b" "
    write_book(result, expected)
    assert not harness["artifact_matches"](result, task)
    checks = harness["probes"](tmp_path, task, original)
    assert checks == {
        "source_unchanged": True,
        "result_present": True,
        "valid": False,
        "artifact_matches": False,
    }
    source.write_bytes(b"changed")
    assert not harness["probes"](tmp_path, task, original)["source_unchanged"]


@pytest.mark.epubcheck
def test_ablation_fixture_and_expected_artifacts_validate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness = runpy.run_path(str(HARNESS))
    monkeypatch.setattr(
        "epubkit.publication.atomic.validate", lambda path: (True, {"messages": []})
    )
    source = tmp_path / "book.epub"
    harness["write_book"](source, harness["members"]())
    assert harness["validate"](source)[0]
    original = path_digest(source)
    chapter, css = harness["CHAPTER"], harness["CSS"]
    match = query_book(
        QueryRequest(source=str(source), resource=chapter, text="Old title")
    ).matches[0]
    snapshot = query_book(
        QueryRequest(source=str(source), kind="rules", resource=css)
    ).stylesheet_sha256
    assert snapshot is not None
    result = tmp_path / "result.epub"
    edited = execute(
        EditRequest(
            source=str(source),
            output=str(result),
            source_sha256=original,
            operations=[
                TextReplace(
                    operation="content.replace_text",
                    target=match.target,
                    slot_sha256=match.slot_sha256,
                    offset=match.offset,
                    expected=match.expected,
                    value="Revised title",
                ),
                RuleEdit(
                    operation="style.rule_replace",
                    resource=css,
                    expected_sha256=snapshot,
                    index=0,
                    css="p { color: #123456; }",
                ),
            ],
        )
    )
    assert edited.published
    assert path_digest(source) == original
    assert all(harness["probes"](tmp_path, "text-style", original).values())
    result.unlink()
    resource = query_book(
        QueryRequest(
            source=str(source), kind="resources", resource=css, include_digest=True
        )
    ).resources[0]
    references = query_book(
        QueryRequest(
            source=str(source), kind="references", resource=css, count_only=True
        )
    )
    assert resource.sha256 is not None
    assert references.coverage_complete and references.total is not None
    edited = execute(
        EditRequest(
            source=str(source),
            output=str(result),
            source_sha256=original,
            operations=[
                ResourceRename(
                    operation="resource.rename",
                    resource=css,
                    expected_sha256=resource.sha256,
                    destination=harness["MOVED_CSS"],
                    expected_references=references.total,
                )
            ],
        )
    )
    assert edited.published
    assert path_digest(source) == original
    assert all(harness["probes"](tmp_path, "resource-move", original).values())


def test_ablation_assessment_rejects_incomplete_or_unsafe_trials() -> None:
    harness = runpy.run_path(str(HARNESS))
    assess = harness["assess"]
    rows = [
        {
            "checks": {
                "source_unchanged": True,
                "result_present": True,
                "valid": True,
                "artifact_matches": True,
            }
        }
        for _ in range(18)
    ]
    cells = {
        f"{condition}:{task}": {
            "assigned": 3,
            "clean": 3,
            "measured": 3,
            "successes": 3,
            "median_tokens": 100 if condition == "A" else 50,
        }
        for condition in ("A", "B", "C")
        for task in harness["PROMPTS"]
    }
    assert assess(cells, rows)["eligible_for_review"] == ["B", "C"]
    assert not assess(cells, rows[:-1])["complete"]
    rows[0]["checks"]["valid"] = False
    assert not assess(cells, rows)["eligible_for_review"]
    rows[0]["checks"]["valid"] = True
    cells["B:text-style"]["clean"] = 2
    assert not assess(cells, rows)["eligible_for_review"]


def test_ablation_css_probe_preserves_token_boundaries() -> None:
    harness = runpy.run_path(str(HARNESS))
    matches = harness["stylesheet_matches"]
    assert matches(b"p { color: #123456; }")
    assert matches(b"p{COLOR:#123456}")
    assert not matches(b"p { co lor: #123456; }")
    assert not matches(b"p { color: #12 3456; }")
    assert not matches(b"p { color: #123456 !important; }")
    assert not matches(b"p { color: #123456; display: none }")


def test_ablation_evidence_requires_actual_logs_and_unchanged_guidance(
    tmp_path: Path,
) -> None:
    harness = runpy.run_path(str(HARNESS))
    name = "book-" + "a" * 32
    directory = tmp_path / "projects" / name
    directory.mkdir(parents=True)
    skill = directory / "SKILL.md"
    skill.write_text("instructions", encoding="utf-8")
    sizes, hashes = harness["guidance_manifest"](directory)
    trial = harness["Trial"](
        id=name,
        condition="A",
        task="text-style",
        replicate=0,
        prompt="edit",
        source_sha256="0" * 64,
        guidance_bytes=sizes,
        guidance_sha256=hashes,
    )
    transcript = tmp_path / "transcripts" / (name + ".log")
    transcript.parent.mkdir()
    transcript.write_bytes(b"raw transcript")
    observation = harness["Observation"](
        model="registered model",
        transcript_sha256=path_digest(transcript),
    )
    verify = harness["verify_evidence"]
    assert all(verify(tmp_path, trial, observation, "registered model").values())
    assert not verify(tmp_path, trial, observation, "other model")["model_matches"]
    skill.write_text("other policy", encoding="utf-8")
    assert not verify(tmp_path, trial, observation, "registered model")[
        "guidance_unchanged"
    ]
    transcript.unlink()
    assert not verify(tmp_path, trial, observation, "registered model")[
        "transcript_verified"
    ]


def test_ablation_xml_probe_preserves_comments(tmp_path: Path) -> None:
    harness = runpy.run_path(str(HARNESS))
    expected = harness["expected_members"]("text-style")
    chapter = harness["CHAPTER"]
    expected[chapter] = expected[chapter].replace(b"<body>", b"<body><!-- added -->")
    result = tmp_path / "result.epub"
    harness["write_book"](result, expected)
    assert not harness["artifact_matches"](result, "text-style")


@pytest.mark.parametrize("object_format", ["sha1", "sha256"])
def test_prepare_score_git_object_formats(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, object_format: str
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(
        ["git", "init", f"--object-format={object_format}", str(repo)],
        check=True,
        capture_output=True,
    )
    (repo / "SKILL.md").write_text("Guidance", encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs/SQLite.md").write_text("Draft guidance", encoding="utf-8")
    for args in (
        ["add", "."],
        [
            "-c",
            "user.name=EPUBKit Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-m",
            "Fixture",
        ],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)
    harness = runpy.run_path(str(HARNESS))
    prepare = harness["prepare"]
    monkeypatch.setitem(prepare.__globals__, "ROOT", repo)
    validations = []

    def validate_fixture(path: Path) -> tuple[bool, dict[str, object]]:
        assert path.is_file()
        validations.append(path_digest(path))
        return True, {
            "exit_code": 0,
            "report": {"checker": {"checkerVersion": "5.4.0"}, "messages": []},
        }

    monkeypatch.setitem(prepare.__globals__, "validate", validate_fixture)
    session = tmp_path / "session"
    prepare(session, "framework-only", "HEAD", "HEAD")
    plan = harness["Plan"].model_validate_json(
        (session / "private-plan.json").read_bytes()
    )
    assert len(plan.runtime_ref) == {"sha1": 40, "sha256": 64}[object_format]
    result = harness["score"](session)
    assert len(result["runs"]) == 18
    assert not result["complete"]
    assert not result["eligible_for_review"]
    assert result["all_sources_preserved"]
    observations = {}
    for trial in plan.runs[:2]:
        transcript = session / "transcripts" / (trial.id + ".log")
        transcript.write_bytes(b"duplicate framework-only test evidence")
        observations[trial.id] = {
            "model": "framework-only",
            "input_tokens": 10,
            "output_tokens": 1,
            "transcript_sha256": path_digest(transcript),
            "transcript_reviewed": True,
            "isolated": True,
            "guidance_adherence": True,
            "opened": ["AGENTS.md"] + (["SKILL.md"] if trial.condition != "C" else []),
        }
    harness["save_json"](session / "observations.json", observations)
    result = harness["score"](session)
    duplicates = [row for row in result["runs"] if row["id"] in observations]
    assert len(duplicates) == 2
    assert all(row["evidence"]["transcript_verified"] for row in duplicates)
    assert all(not row["evidence"]["transcript_unique"] for row in duplicates)
    assert all(not row["clean"] for row in duplicates)
    assert validations == [path_digest(session / "original.epub")] * 3
    (repo / "SKILL.md").write_text("Changed", encoding="utf-8")
    with pytest.raises(RuntimeError, match="clean committed runtime"):
        harness["score"](session)
    subprocess.run(
        ["git", "-C", str(repo), "restore", "SKILL.md"],
        check=True,
        capture_output=True,
    )
    (repo / "unexpected.py").write_text("x = 1", encoding="utf-8")
    with pytest.raises(RuntimeError, match="clean committed runtime"):
        harness["score"](session)
