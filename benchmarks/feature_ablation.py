from collections.abc import Collection

from pydantic import ValidationError

from epubkit.models import Contract


class FeatureAnswer(Contract):
    facts: list[str]
    summary: str


def score_answer(
    payload: object, expected: Collection[str], vocabulary: Collection[str]
) -> dict[str, object]:
    raw = payload.get("facts") if isinstance(payload, dict) else None
    facts = (
        {value for value in raw if isinstance(value, str)}
        if isinstance(raw, list)
        else set()
    )
    expected_facts = set(expected)
    known = set(vocabulary)
    if not expected_facts <= known:
        raise ValueError("Expected facts must belong to the registered vocabulary")
    missing = expected_facts - facts
    conflicting = (facts & known) - expected_facts
    try:
        answer = FeatureAnswer.model_validate(payload)
    except ValidationError:
        compliant = False
    else:
        compliant = facts <= known and len(answer.facts) == len(facts)
    return {
        "facts_correct": not missing and not conflicting,
        "format_compliant": compliant,
        "missing_facts": sorted(missing),
        "conflicting_facts": sorted(conflicting),
    }
