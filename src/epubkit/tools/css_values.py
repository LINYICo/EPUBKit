from copy import copy
from importlib import import_module
from typing import Any

from epubkit.models import EPUBError
from epubkit.tools.css_selectors import meaningful
from epubkit.tools.styles import css

colors: Any = import_module("tinycss2.color3")

WIDE = {"initial", "inherit", "unset", "revert", "revert-layer"}
FONT_DEFAULTS = {
    "font-family": "",
    "font-size": "",
    "font-style": "normal",
    "font-weight": "normal",
    "line-height": "normal",
}
SIZE_WORDS = {
    "xx-small",
    "x-small",
    "small",
    "medium",
    "large",
    "x-large",
    "xx-large",
    "xxx-large",
    "smaller",
    "larger",
}
LENGTH_UNITS = {
    "px",
    "pt",
    "pc",
    "in",
    "cm",
    "mm",
    "q",
    "em",
    "rem",
    "ex",
    "ch",
    "vw",
    "vh",
    "vmin",
    "vmax",
}


def length(token: Any) -> bool:
    return (
        token.type == "dimension"
        and token.lower_unit in LENGTH_UNITS
        and token.value >= 0
    ) or (token.type == "percentage" and token.value >= 0) or (
        token.type == "number" and token.value == 0
    )


def font_size(token: Any) -> bool:
    return length(token) or (
        token.type == "ident" and token.lower_value in SIZE_WORDS
    )


def font_parts(tokens: list[Any]) -> dict[str, str] | None:
    parts = meaningful(tokens)
    values = dict(FONT_DEFAULTS)
    seen: set[str] = set()
    index = 0
    while index < len(parts) and not font_size(parts[index]):
        token = parts[index]
        if token.type == "ident" and token.lower_value == "normal":
            if "normal" in seen:
                return None
            seen.add("normal")
        elif token.type == "ident" and token.lower_value in {"italic", "oblique"}:
            if "font-style" in seen:
                return None
            seen.add("font-style")
            values["font-style"] = token.lower_value
        elif (
            token.type == "ident"
            and token.lower_value in {"bold", "bolder", "lighter"}
        ) or (token.type == "number" and 1 <= token.value <= 1000):
            if "font-weight" in seen:
                return None
            seen.add("font-weight")
            values["font-weight"] = css.serialize([token])
        else:
            return None
        index += 1
    if index == len(parts):
        return None
    values["font-size"] = css.serialize([parts[index]])
    index += 1
    if (
        index < len(parts)
        and parts[index].type == "literal"
        and parts[index].value == "/"
    ):
        index += 1
        if index == len(parts):
            return None
        token = parts[index]
        if not (
            length(token)
            or (token.type == "number" and token.value >= 0)
            or (token.type == "ident" and token.lower_value == "normal")
        ):
            return None
        values["line-height"] = css.serialize([token])
        index += 1
    families = parts[index:]
    if not families:
        return None
    groups: list[list[Any]] = [[]]
    for token in families:
        if token.type == "literal" and token.value == ",":
            groups.append([])
        else:
            groups[-1].append(token)
    for group in groups:
        if not group:
            return None
        if len(group) == 1 and group[0].type == "string":
            continue
        if any(token.type != "ident" or token.lower_value in WIDE for token in group):
            return None
    values["font-family"] = ", ".join(
        " ".join(css.serialize([token]) for token in group) for group in groups
    )
    return values


def shorthand_value(name: str, prop: str, value: str) -> str | None:
    tokens = meaningful(css.parse_component_value_list(value))
    if (
        len(tokens) == 1
        and tokens[0].type == "ident"
        and tokens[0].lower_value in WIDE
    ):
        return tokens[0].lower_value
    if name == "font":
        parts = font_parts(tokens)
        return parts.get(prop) if parts is not None else None
    if name == "background" and len(tokens) == 1:
        token = tokens[0]
        if token.type == "ident" and token.lower_value == "none":
            return "transparent"
        if colors.parse_color(token) is not None:
            return css.serialize(tokens)
    return None


def token_children(token: Any) -> tuple[str, list[Any]] | None:
    if token.type == "function":
        return "arguments", token.arguments
    if token.type in {"() block", "[] block", "{} block"}:
        return "content", token.content
    return None


def var_parts(token: Any) -> tuple[str, list[Any] | None] | None:
    before = []
    fallback = None
    for index, part in enumerate(token.arguments):
        if part.type == "literal" and part.value == ",":
            fallback = token.arguments[index + 1 :]
            break
        before.append(part)
    name = meaningful(before)
    if (
        len(name) != 1
        or name[0].type != "ident"
        or not name[0].value.startswith("--")
    ):
        return None
    return name[0].value, fallback


def variable_names(tokens: list[Any], depth: int = 0) -> set[str]:
    if depth > 32:
        raise EPUBError("RESOURCE_LIMIT", "CSS value nesting exceeds limit")
    names: set[str] = set()
    for token in tokens:
        if token.type == "function" and token.lower_name == "var":
            parts = var_parts(token)
            if parts is not None:
                names.add(parts[0])
        children = token_children(token)
        if children is not None:
            names.update(variable_names(children[1], depth + 1))
    return names


class VariableResolver:
    def __init__(self, local: dict[str, str], inherited: dict[str, list[Any] | None]):
        self.local = {
            name: css.parse_component_value_list(value) for name, value in local.items()
        }
        self.inherited = inherited
        self.values: dict[str, list[Any] | None] = {}
        self.graph = {
            name: variable_names(tokens) & self.local.keys()
            for name, tokens in self.local.items()
        }
        self.cycles: set[str] = set()
        self.indices: dict[str, int] = {}
        self.low: dict[str, int] = {}
        self.stack: list[str] = []
        self.active: set[str] = set()
        self.steps = 0
        self.expanded_bytes = 0
        for name in self.graph:
            if name not in self.indices:
                self.visit(name, 0)

    def visit(self, name: str, depth: int) -> None:
        if depth >= 32:
            raise EPUBError("RESOURCE_LIMIT", "CSS variable dependency depth exceeded")
        index = len(self.indices)
        self.indices[name] = self.low[name] = index
        self.stack.append(name)
        self.active.add(name)
        for target in sorted(self.graph[name]):
            if target not in self.indices:
                self.visit(target, depth + 1)
                self.low[name] = min(self.low[name], self.low[target])
            elif target in self.active:
                self.low[name] = min(self.low[name], self.indices[target])
        if self.low[name] != index:
            return
        component = []
        while self.stack:
            member = self.stack.pop()
            self.active.remove(member)
            component.append(member)
            if member == name:
                break
        if len(component) > 1 or name in self.graph[name]:
            self.cycles.update(component)

    def check_expansion(self, tokens: list[Any]) -> None:
        remaining = 100_000
        stack = [(iter(tokens), 0)]
        while stack:
            iterator, depth = stack[-1]
            token = next(iterator, None)
            if token is None:
                stack.pop()
                continue
            remaining -= 1
            children = token_children(token)
            if children is None:
                remaining -= len(css.serialize([token]))
            else:
                if depth >= 32:
                    raise EPUBError(
                        "RESOURCE_LIMIT", "CSS expanded nesting exceeds limit"
                    )
                remaining -= len(getattr(token, "name", "")) + 4
                stack.append((iter(children[1]), depth + 1))
            if remaining < 0:
                raise EPUBError("RESOURCE_LIMIT", "CSS expanded value exceeds limit")

    def resolve(self, name: str, depth: int = 0) -> list[Any] | None:
        if depth > 32:
            raise EPUBError("RESOURCE_LIMIT", "CSS variable expansion depth exceeded")
        if name in self.values:
            return self.values[name]
        if name not in self.local:
            return self.inherited.get(name)
        tokens = self.local[name]
        parts = meaningful(tokens)
        word = (
            parts[0].lower_value
            if len(parts) == 1 and parts[0].type == "ident"
            else ""
        )
        if name in self.cycles or word in {"initial", "revert", "revert-layer"}:
            value = None
        elif word in {"inherit", "unset"}:
            value = self.inherited.get(name)
        else:
            value = self.expand(tokens, depth + 1)
        if value is not None:
            self.check_expansion(value)
            size = len(css.serialize(value))
            self.expanded_bytes += size
            if size > 100_000 or self.expanded_bytes > 1_000_000:
                raise EPUBError("RESOURCE_LIMIT", "CSS expanded variable size exceeded")
        self.values[name] = value
        return value

    def expand(self, tokens: list[Any], depth: int = 0) -> list[Any] | None:
        if depth > 32:
            raise EPUBError("RESOURCE_LIMIT", "CSS variable expansion depth exceeded")
        result: list[Any] = []
        for token in tokens:
            self.steps += 1
            if self.steps > 100_000:
                raise EPUBError(
                    "RESOURCE_LIMIT", "CSS variable expansion limit exceeded"
                )
            if token.type == "function" and token.lower_name == "var":
                parts = var_parts(token)
                if parts is None:
                    return None
                name, fallback = parts
                value = self.resolve(name, depth + 1)
                if value is None and fallback is not None:
                    value = self.expand(fallback, depth + 1)
                if value is None:
                    return None
                result.extend(value)
            else:
                children = token_children(token)
                if children is not None:
                    value = self.expand(children[1], depth + 1)
                    if value is None:
                        return None
                    token = copy(token)
                    setattr(token, children[0], value)
                result.append(token)
            if len(result) > 10_000:
                raise EPUBError("RESOURCE_LIMIT", "CSS expanded value exceeds limit")
        self.check_expansion(result)
        return result

    def environment(self) -> dict[str, list[Any] | None]:
        result = dict(self.inherited)
        for name in self.local:
            result[name] = self.resolve(name)
        return result
