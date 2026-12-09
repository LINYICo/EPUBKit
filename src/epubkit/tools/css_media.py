from typing import Any

from epubkit.models import MediaContext
from epubkit.tools.css_selectors import meaningful, selector_branches


def feature(tokens: list[Any], context: MediaContext) -> bool | None:
    parts = meaningful(tokens)
    if (
        len(parts) != 3
        or parts[0].type != "ident"
        or parts[1].type != "literal"
        or parts[1].value != ":"
    ):
        return None
    name, value = parts[0].lower_value, parts[2]
    if name == "orientation":
        if value.type != "ident" or value.lower_value not in {"portrait", "landscape"}:
            return None
        if context.width_px is None or context.height_px is None:
            return None
        landscape = context.width_px > context.height_px
        return landscape == (value.lower_value == "landscape")
    if name == "prefers-color-scheme":
        if (
            value.type != "ident"
            or value.lower_value not in {"light", "dark"}
            or context.color_scheme is None
        ):
            return None
        return value.lower_value == context.color_scheme
    bound = "equal"
    if name.startswith("min-"):
        bound, name = "min", name[4:]
    elif name.startswith("max-"):
        bound, name = "max", name[4:]
    if name not in {"width", "height"}:
        return None
    if value.type == "dimension" and value.lower_unit == "px":
        threshold = value.value
    elif value.type == "number" and value.value == 0:
        threshold = 0
    else:
        return None
    if threshold < 0:
        return None
    actual = context.width_px if name == "width" else context.height_px
    if actual is None:
        return None
    if bound == "min":
        return actual >= threshold
    if bound == "max":
        return actual <= threshold
    return actual == threshold


def media_branch(tokens: list[Any], context: MediaContext) -> bool | None:
    parts = meaningful(tokens)
    if not parts:
        return None
    results: list[bool | None] = []
    index = 0
    if parts[0].type == "ident" and parts[0].lower_value == "only":
        index += 1
        if index == len(parts) or parts[index].type != "ident":
            return None
    if parts[index].type == "ident":
        name = parts[index].lower_value
        if name == "all":
            results.append(True)
        elif name in {
            "screen",
            "print",
            "handheld",
            "aural",
            "braille",
            "embossed",
            "projection",
            "speech",
            "tty",
            "tv",
        }:
            results.append(
                None if context.media_type is None else context.media_type == name
            )
        else:
            return None
        index += 1
    while index < len(parts):
        if results:
            token = parts[index]
            if token.type != "ident" or token.lower_value != "and":
                return None
            index += 1
        if index >= len(parts) or parts[index].type != "() block":
            return None
        results.append(feature(parts[index].content, context))
        index += 1
    if not results:
        return None
    if False in results:
        return False
    return None if None in results else True


def media_matches(tokens: list[Any], context: MediaContext | None) -> bool | None:
    if not meaningful(tokens):
        return True
    results = [
        media_branch(branch, context or MediaContext())
        for branch in selector_branches(tokens)
    ]
    if True in results:
        return True
    return None if None in results else False
