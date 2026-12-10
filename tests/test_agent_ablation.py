import runpy
from pathlib import Path

import pytest

from epubkit.book.archive import path_digest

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
    for task in harness["PROMPTS"]:
        harness["write_book"](
            tmp_path / "result.epub", harness["expected_members"](task)
        )
        assert all(harness["probes"](tmp_path, task, original).values())
