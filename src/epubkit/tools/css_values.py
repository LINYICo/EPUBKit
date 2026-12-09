from typing import Any

from epubkit.models import EPUBError
from epubkit.tools.css_selectors import meaningful

WIDE = {"initial", "inherit", "unset", "revert", "revert-layer"}


def variable_names(tokens: list[Any], depth: int = 0) -> set[str]:
    if depth > 32:
        raise EPUBError("RESOURCE_LIMIT", "CSS value nesting exceeds limit")
    names: set[str] = set()
    for token in tokens:
        if token.type == "function":
            if token.lower_name == "var":
                args = meaningful(token.arguments)
                if (
                    args
                    and args[0].type == "ident"
                    and args[0].value.startswith("--")
                    and (
                        len(args) == 1
                        or (args[1].type == "literal" and args[1].value == ",")
                    )
                ):
                    names.add(args[0].value)
            names.update(variable_names(token.arguments, depth + 1))
        elif token.type in {"() block", "[] block", "{} block"}:
            names.update(variable_names(token.content, depth + 1))
    return names
