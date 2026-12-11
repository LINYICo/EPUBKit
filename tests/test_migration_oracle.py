import pytest

from benchmarks.migration_oracle import equivalent_xhtml

LEGACY = (
    b'<?xml version="1.0"?>'
    b'<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" '
    b'"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
    b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en">'
    b'<head><title>Title</title></head><body><p id="one">Text</p>'
    b'<table summary="Description"><tr><td>Cell</td></tr></table></body></html>'
)
MODERN = (
    b'<?xml version="1.0"?>'
    b"<!DOCTYPE html>"
    b'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="en" lang="en">'
    b'<head><title>Title</title></head><body><p id="one">Text</p>'
    b'<table aria-description="Description"><tr><td>Cell</td></tr></table>'
    b"</body></html>"
)


def test_allowed_legacy_normalization() -> None:
    assert equivalent_xhtml(LEGACY, MODERN)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"Text", b"Changed"),
        (b'id="one"', b'id="two"'),
        (b"Description", b"Other"),
        (b'lang="en"', b'lang="fr"'),
        (b"<p", b"<p class='new'"),
    ],
)
def test_reject_unauthorized_changes(old: bytes, new: bytes) -> None:
    assert not equivalent_xhtml(LEGACY, MODERN.replace(old, new))


def test_title_may_only_copy_registered_authored_label() -> None:
    empty = LEGACY.replace(b"<title>Title</title>", b"<title></title>")
    assert equivalent_xhtml(empty, MODERN, title="Title")
    assert not equivalent_xhtml(empty, MODERN)
    assert not equivalent_xhtml(empty, MODERN, title="Different")
