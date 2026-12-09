from importlib import import_module
from typing import Any

from epubkit.tools.styles import css, selectors

nth: Any = import_module("tinycss2.nth")

STATIC_PSEUDOS = {
    "root",
    "empty",
    "first-child",
    "last-child",
    "only-child",
    "first-of-type",
    "last-of-type",
    "only-of-type",
}
STATIC_FUNCTIONS = {"is", "not", "where", "lang"}
NTH_FUNCTIONS = {"nth-child", "nth-last-child", "nth-of-type", "nth-last-of-type"}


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


def namespace_bindings(rules: list[Any]) -> tuple[dict[str | None, str], bool]:
    bindings: dict[str | None, str] = {}
    closed = False
    valid = True
    for rule in rules:
        if rule.type in {"whitespace", "comment"}:
            continue
        if rule.type == "at-rule" and rule.lower_at_keyword in {"charset", "import"}:
            continue
        if rule.type == "at-rule" and rule.lower_at_keyword == "namespace":
            tokens = meaningful(rule.prelude)
            if closed or rule.content is not None:
                valid = False
                continue
            if len(tokens) == 1:
                prefix = None
                uri = css_uri(tokens[0])
            elif len(tokens) == 2 and tokens[0].type == "ident":
                prefix = tokens[0].value
                uri = css_uri(tokens[1])
            else:
                valid = False
                continue
            if not uri:
                valid = False
                continue
            bindings[prefix] = uri
        else:
            closed = True
    return bindings, valid


def selector_branches(tokens: list[Any]) -> list[list[Any]]:
    branches: list[list[Any]] = [[]]
    for token in tokens:
        if token.type == "literal" and token.value == ",":
            branches.append([])
        else:
            branches[-1].append(token)
    return branches


def static_selector(tokens: list[Any], depth: int = 0) -> bool:
    if depth > 32:
        return False
    for index, token in enumerate(tokens):
        if token.type == "error":
            return False
        if token.type != "literal" or token.value != ":":
            continue
        following = index + 1
        while following < len(tokens) and tokens[following].type == "comment":
            following += 1
        if following == len(tokens):
            return False
        pseudo = tokens[following]
        if pseudo.type == "ident" and pseudo.lower_value in STATIC_PSEUDOS:
            continue
        if pseudo.type == "function":
            name = pseudo.lower_name
            if name in STATIC_FUNCTIONS and static_selector(
                pseudo.arguments, depth + 1
            ):
                continue
            if name in NTH_FUNCTIONS and nth.parse_nth(pseudo.arguments) is not None:
                continue
        return False
    return True


def compile_static(
    tokens: list[Any], namespaces: dict[str | None, str]
) -> tuple[list[Any], bool]:
    try:
        selectors.compile_selector_list(tokens, namespaces=namespaces)
    except selectors.SelectorError, RecursionError:
        return [], False
    compiled = []
    incomplete = False
    for branch in selector_branches(tokens):
        if not meaningful(branch):
            return [], False
        if not static_selector(branch):
            incomplete = True
            continue
        try:
            items = selectors.compile_selector_list(branch, namespaces=namespaces)
        except selectors.SelectorError, RecursionError:
            return [], False
        if any(item.pseudo_element is not None for item in items):
            incomplete = True
            continue
        compiled.extend(items)
    return compiled, not incomplete
