from epubkit.models import EPUBError
from epubkit.tools.css.selectors import meaningful, selector_branches
from epubkit.tools.css.syntax import css


def unicode_ranges(value: str) -> list[tuple[int, int]] | None:
    intervals = []
    for branch in selector_branches(css.parse_component_value_list(value)):
        tokens = meaningful(branch)
        if len(tokens) != 1 or tokens[0].type != "unicode-range":
            return None
        start, end = tokens[0].start, tokens[0].end
        if not 0 <= start <= end <= 0x10FFFF:
            return None
        intervals.append((start, end))
        if len(intervals) > 4096:
            raise EPUBError("RESOURCE_LIMIT", "Unicode range count exceeds limit")
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged
