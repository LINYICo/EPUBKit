from collections.abc import Iterator
from importlib import import_module
from typing import Any

from epubkit.book.archive import MAX_XML_BYTES
from epubkit.models import EPUBError

css: Any = import_module("tinycss2")
selectors: Any = import_module("cssselect2")


COMMON_GROUPS = {"media", "supports", "layer", "container"}
GROUP_RULES = COMMON_GROUPS | {"keyframes", "-webkit-keyframes"}
REFERENCE_GROUPS = COMMON_GROUPS | {"starting-style"}
CASCADE_GROUPS = COMMON_GROUPS | {"scope"}
DEPENDENCY_GROUPS = CASCADE_GROUPS | {"starting-style"}


def grouping_rule(rule: Any, groups: set[str]) -> bool:
    return (
        rule.type == "at-rule"
        and rule.lower_at_keyword in groups
        and rule.content is not None
    )


def value_text(declaration: Any) -> str:
    return css.serialize(declaration.value).strip()


def canonical_property(name: str) -> str:
    name = name.lower()
    return "font-width" if name == "font-stretch" else name


def meaningful(tokens: list[Any]) -> list[Any]:
    return [token for token in tokens if token.type not in {"whitespace", "comment"}]


def css_uri(token: Any) -> str | None:
    if token.type in {"string", "url"}:
        return token.value
    if token.type == "function" and token.lower_name == "url":
        args = meaningful(token.arguments)
        if len(args) == 1 and args[0].type == "string":
            return args[0].value
    return None


def parse_blocks(
    source: str | list[Any],
    excluded: str,
    *,
    skip_whitespace: bool = False,
    skip_comments: bool = False,
) -> list[Any]:
    items = css.parse_blocks_contents(
        source, skip_whitespace=skip_whitespace, skip_comments=skip_comments
    )
    for index, item in enumerate(items):
        if item.type == excluded:
            items[index] = css.ast.ParseError(
                item.source_line, item.source_column, "invalid", "Unsupported CSS block"
            )
    return items


def parse_rules(source: str | list[Any]) -> list[Any]:
    return parse_blocks(source, "declaration")


def walk_rules(
    rules: list[Any],
    groups: set[str],
    prefix: tuple[int, ...] = (),
    conditions: tuple[str, ...] = (),
) -> Iterator[tuple[Any, tuple[int, ...], tuple[str, ...]]]:
    if len(prefix) > 32:
        raise EPUBError("RESOURCE_LIMIT", "CSS rule nesting exceeds limit")
    for index, rule in enumerate(rules):
        address = (*prefix, index)
        if grouping_rule(rule, groups):
            label = (
                "@" + rule.lower_at_keyword + " " + css.serialize(rule.prelude).strip()
            )
            yield from walk_rules(
                parse_rules(rule.content), groups, address, (*conditions, label)
            )
        else:
            yield rule, address, conditions


def parse_declarations(
    source: str | list[Any],
    *,
    skip_whitespace: bool = False,
    skip_comments: bool = False,
) -> list[Any]:
    return parse_blocks(
        source,
        "qualified-rule",
        skip_whitespace=skip_whitespace,
        skip_comments=skip_comments,
    )


def replace_rule_content(rule: Any, items: list[Any]) -> None:
    rule.content = css.parse_component_value_list(css.serialize(items))


def stylesheet_bytes(rules: list[Any], *, bom: bool = False) -> bytes:
    prefix = b"\xef\xbb\xbf" if bom else b""
    data = prefix + css.serialize(rules).encode("utf-8")
    if len(data) > MAX_XML_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Edited CSS exceeds byte limit")
    return data


def valid_tokens(tokens: list[Any], depth: int = 0) -> bool:
    if depth > 64:
        return False
    for token in tokens:
        if token.type in {"error", "{} block", "at-keyword"}:
            return False
        if token.type == "function" and not valid_tokens(token.arguments, depth + 1):
            return False
        if token.type in {"[] block", "() block"} and not valid_tokens(
            token.content, depth + 1
        ):
            return False
    return True


def validate_declarations(declarations: list[Any], message: str) -> None:
    if any(
        item.type not in {"declaration", "comment", "whitespace"}
        or (item.type == "declaration" and not valid_tokens(item.value))
        for item in declarations
    ):
        raise EPUBError("INVALID_CSS", message)


def validate_stylesheet(data: bytes) -> None:
    try:
        data.decode("utf-8-sig")
    except UnicodeError as exc:
        raise EPUBError("INVALID_CSS", "Stylesheet must be UTF-8") from exc
    rules, encoding = css.parse_stylesheet_bytes(data)
    if encoding.name != "utf-8" or any(rule.type == "error" for rule in rules):
        raise EPUBError("INVALID_CSS", "Stylesheet must be valid UTF-8 CSS")
