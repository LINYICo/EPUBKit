from math import isfinite
from typing import Any, Literal

from epubkit.models import FontFaceMatch
from epubkit.tools.css_selectors import meaningful
from epubkit.tools.styles import css

Match = Literal["match", "mismatch", "unknown"]

WIDTHS = {
    "ultra-condensed": 50.0,
    "extra-condensed": 62.5,
    "condensed": 75.0,
    "semi-condensed": 87.5,
    "normal": 100.0,
    "semi-expanded": 112.5,
    "expanded": 125.0,
    "extra-expanded": 150.0,
    "ultra-expanded": 200.0,
}


def numeric(token: Any, prop: str) -> float | None:
    if token.type == "ident":
        value = token.lower_value
        if prop == "font-width":
            return WIDTHS.get(value)
        return {"normal": 400.0, "bold": 700.0}.get(value)
    if (
        prop == "font-weight"
        and token.type == "number"
        and isfinite(token.value)
        and 1 <= token.value <= 1000
    ):
        return float(token.value)
    if (
        prop == "font-width"
        and token.type == "percentage"
        and isfinite(token.value)
        and token.value >= 0
    ):
        return float(token.value)
    return None


def numeric_range(value: str, prop: str) -> tuple[float, float] | None:
    tokens = meaningful(css.parse_component_value_list(value))
    if len(tokens) not in {1, 2}:
        return None
    expected = "number" if prop == "font-weight" else "percentage"
    if len(tokens) == 2 and any(token.type != expected for token in tokens):
        return None
    lower = numeric(tokens[0], prop)
    upper = numeric(tokens[-1], prop)
    if lower is None or upper is None or lower > upper:
        return None
    return lower, upper


def requested_number(value: str | None, prop: str) -> float | None:
    if value is None:
        return None
    tokens = meaningful(css.parse_component_value_list(value))
    return numeric(tokens[0], prop) if len(tokens) == 1 else None


def angle(token: Any) -> float | None:
    if token.type != "dimension" or token.lower_unit != "deg":
        return None
    value = token.value
    return float(value) if isfinite(value) and -90 <= value <= 90 else None


def style_range(value: str) -> tuple[str, float, float] | None:
    tokens = meaningful(css.parse_component_value_list(value))
    if not tokens or tokens[0].type != "ident":
        return None
    name = tokens[0].lower_value
    if name in {"normal", "italic"} and len(tokens) == 1:
        return name, 0.0, 0.0
    if name != "oblique" or len(tokens) > 3:
        return None
    if len(tokens) == 1:
        return name, 14.0, 14.0
    lower, upper = angle(tokens[1]), angle(tokens[-1])
    if lower is None or upper is None or lower > upper:
        return None
    return name, lower, upper


def compare_number(
    requested: float | None, interval: tuple[float, float] | None
) -> Match:
    if requested is None or interval is None:
        return "unknown"
    return "match" if interval[0] <= requested <= interval[1] else "mismatch"


def compare_style(requested: str | None, descriptor: str) -> Match:
    actual = style_range(requested) if requested is not None else None
    face = style_range(descriptor)
    if actual is None or face is None or actual[1] != actual[2]:
        return "unknown"
    return (
        "match"
        if actual[0] == face[0] and face[1] <= actual[1] <= face[2]
        else "mismatch"
    )


def descriptor_match(
    descriptors: dict[str, str],
    weight: float | None,
    style: str | None,
    width: float | None,
) -> FontFaceMatch:
    weights = compare_number(
        weight, numeric_range(descriptors.get("font-weight", "normal"), "font-weight")
    )
    styles = compare_style(style, descriptors.get("font-style", "normal"))
    widths = compare_number(
        width, numeric_range(descriptors.get("font-width", "normal"), "font-width")
    )
    status: Match = (
        "mismatch"
        if "mismatch" in (weights, styles, widths)
        else "unknown"
        if "unknown" in (weights, styles, widths)
        else "match"
    )
    return FontFaceMatch(weight=weights, style=styles, width=widths, status=status)
