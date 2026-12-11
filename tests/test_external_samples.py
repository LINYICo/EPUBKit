import hashlib

import pytest

from benchmarks.external_samples import verified_bytes


def test_external_sample_requires_exact_registered_bytes() -> None:
    expected = b"example"
    entry = {
        "path": "book.epub",
        "bytes": len(expected),
        "sha256": hashlib.sha256(expected).hexdigest(),
    }
    assert verified_bytes(expected, entry) == expected
    with pytest.raises(ValueError, match="Unregistered bytes"):
        verified_bytes(b"changed", entry)
    with pytest.raises(ValueError, match="Unregistered bytes"):
        verified_bytes(expected + b"\x00", entry)
