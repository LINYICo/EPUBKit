import posixpath
import re
from urllib.parse import quote, unquote, urlsplit

from epubkit.book.archive import check_name
from epubkit.models import EPUBError


def decode_fragment(fragment: str) -> str:
    if re.search(r"%(?![0-9a-fA-F]{2})", fragment):
        raise ValueError("Invalid fragment percent encoding")
    return unquote(fragment, errors="strict")


def resolve_resource(base: str, href: str) -> str:
    try:
        uri = urlsplit(href)
        if (
            uri.scheme
            or uri.netloc
            or uri.query
            or uri.fragment
            or not uri.path
            or uri.path.startswith("/")
            or uri.path.endswith("/")
            or re.search(r"%(?![0-9a-fA-F]{2})", uri.path)
            or re.search(r"%2f|%5c|%00", uri.path, re.IGNORECASE)
            or any(ord(char) <= 32 or ord(char) == 127 for char in href)
        ):
            raise ValueError("Unsupported local resource URI")
        path = unquote(uri.path, errors="strict")
        if path.startswith("/") or "\\" in path or "\x00" in path:
            raise ValueError("Unsafe local path")
        result = posixpath.normpath(posixpath.join(posixpath.dirname(base), path))
        check_name(result)
        return result
    except ValueError as exc:
        raise EPUBError(
            "UNSUPPORTED_URI", f"Cannot resolve local resource: {href}"
        ) from exc


def relative_href(base: str, resource: str) -> str:
    check_name(base)
    check_name(resource)
    return quote(
        posixpath.relpath(resource, posixpath.dirname(base) or "."), safe="/-._~"
    )
