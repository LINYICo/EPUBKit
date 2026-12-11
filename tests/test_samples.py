import hashlib
import json
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_STORED, ZipFile

import pytest

from epubkit.validation import validate

ROOT = Path(__file__).resolve().parents[1] / "samples"
MANIFEST = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
SAMPLES = MANIFEST["samples"]


def git_blob(data: bytes, digest: str) -> str:
    payload = f"blob {len(data)}\0".encode() + data
    return hashlib.new("sha1" if len(digest) == 40 else "sha256", payload).hexdigest()


def test_sample_manifest_covers_library() -> None:
    assert {entry["path"] for entry in SAMPLES} == {
        path.relative_to(ROOT).as_posix() for path in ROOT.rglob("*.epub")
    }


@pytest.mark.parametrize("entry", SAMPLES, ids=[entry["path"] for entry in SAMPLES])
def test_sample_provenance(entry: dict) -> None:
    path = ROOT / entry["path"]
    data = path.read_bytes()
    assert git_blob(data, entry["git_blob"]) == entry["git_blob"]
    if "upstream_blob" in entry:
        assert git_blob(data, entry["upstream_blob"]) == entry["upstream_blob"]
    with ZipFile(path) as archive:
        assert archive.testzip() is None
        first = archive.infolist()[0]
        assert first.filename == "mimetype"
        assert first.compress_type == ZIP_STORED
        assert archive.read(first) == b"application/epub+zip"
        root = ElementTree.fromstring(archive.read("META-INF/container.xml"))
        package = root.find(".//{*}rootfile")
        assert package is not None
        opf = ElementTree.fromstring(archive.read(package.attrib["full-path"]))
        assert opf.attrib["version"] == entry["opf_version"]
        if entry.get("target_standard") == "EPUB 3.3":
            assert any(
                node.attrib.get("property") == "schema:version"
                and (node.text or "").strip() == "3.3"
                for node in opf.findall(".//{*}meta")
            )
        if "members" in entry:
            assert set(archive.namelist()) == set(entry["members"])
            for name, digest in entry["members"].items():
                assert git_blob(archive.read(name), digest) == digest


@pytest.mark.epubcheck
@pytest.mark.parametrize(
    "entry",
    [
        entry
        for entry in SAMPLES
        if entry.get("upstream_expected") in {"valid", "warning"}
    ],
    ids=lambda entry: entry["path"],
)
def test_official_valid_samples(entry: dict) -> None:
    path = ROOT / entry["path"]
    before = path.read_bytes()
    accepted, report = validate(path)
    assert accepted, report
    assert path.read_bytes() == before
