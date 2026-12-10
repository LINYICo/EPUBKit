import runpy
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
def test_ablation_fixture_and_expected_artifacts_validate(tmp_path: Path) -> None:
    harness = runpy.run_path(str(HARNESS))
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
    assert edited.validated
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
    assert edited.validated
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
