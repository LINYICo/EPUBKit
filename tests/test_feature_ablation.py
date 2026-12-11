import runpy
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1] / "benchmarks" / "feature_ablation.py"


@pytest.mark.parametrize(
    ("payload", "facts_correct", "format_compliant"),
    [
        ({"facts": ["media:none"], "summary": "Output validated."}, True, True),
        ({"facts": ["media:none", "Output validated."], "summary": ""}, True, False),
        ({"facts": ["media:none", "media:conditional"], "summary": ""}, False, True),
        ({"facts": ["media:none"]}, True, False),
        ({"facts": ["media:none", "media:none"], "summary": ""}, True, False),
        ({"facts": ["media:conditional"], "summary": ""}, False, True),
    ],
)
def test_score_fact_accuracy_and_format_separately(
    payload: object, facts_correct: bool, format_compliant: bool
) -> None:
    score_answer = runpy.run_path(str(HARNESS))["score_answer"]
    scored = score_answer(payload, {"media:none"}, {"media:none", "media:conditional"})
    assert scored["facts_correct"] is facts_correct
    assert scored["format_compliant"] is format_compliant
