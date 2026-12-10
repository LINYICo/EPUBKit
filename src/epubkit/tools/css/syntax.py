from importlib import import_module
from typing import Any

from epubkit.book.archive import MAX_XML_BYTES
from epubkit.models import EPUBError

css: Any = import_module("tinycss2")
selectors: Any = import_module("cssselect2")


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
