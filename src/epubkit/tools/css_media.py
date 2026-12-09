from typing import Any

from epubkit.models import MediaContext
from epubkit.tools.css_selectors import meaningful, selector_branches


def media_matches(tokens: list[Any], context: MediaContext | None) -> bool | None:
    if not meaningful(tokens):
        return True
    unknown = False
    for branch in selector_branches(tokens):
        parts = meaningful(branch)
        if len(parts) != 1 or parts[0].type != "ident":
            unknown = True
            continue
        name = parts[0].lower_value
        if name == "all":
            return True
        if (
            name not in {"screen", "print", "handheld", "speech"}
            or context is None
            or context.media_type is None
        ):
            unknown = True
        elif name == context.media_type:
            return True
    return None if unknown else False
