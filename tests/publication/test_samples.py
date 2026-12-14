import hashlib
import json
import subprocess
import tarfile
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZIP_STORED, ZipFile

import pytest

from epubkit.samples import sample_root
from epubkit.validation import validate

ROOT = sample_root()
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
    [entry for entry in SAMPLES if entry.get("upstream_expected") in {"valid", "warning"}],
    ids=lambda entry: entry["path"],
)
def test_official_valid_samples(entry: dict) -> None:
    path = ROOT / entry["path"]
    before = path.read_bytes()
    accepted, report = validate(path)
    assert accepted, report
    assert path.read_bytes() == before


def test_packaged_samples(tmp_path: Path, pytestconfig: pytest.Config) -> None:
    subprocess.run(
        ["uv", "build", "--offline", "--out-dir", str(tmp_path)],
        cwd=pytestconfig.rootpath,
        check=True,
    )
    (wheel,) = tmp_path.glob("*.whl")
    (source,) = tmp_path.glob("*.tar.gz")
    with ZipFile(wheel) as binary, tarfile.open(source) as archive:
        license_text = (pytestconfig.rootpath / "LICENSE").read_bytes()
        (license_file,) = (
            name for name in binary.namelist() if name.endswith(".dist-info/licenses/LICENSE")
        )
        assert binary.read(license_file) == license_text
        stream = archive.extractfile(f"{source.name.removesuffix('.tar.gz')}/LICENSE")
        assert stream is not None
        with stream:
            assert stream.read() == license_text
        members = {
            name.partition("/src/")[2]: name for name in archive.getnames() if "/src/" in name
        }
        for path in ROOT.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            name = "epubkit/samples/" + path.relative_to(ROOT).as_posix()
            stream = archive.extractfile(members[name])
            assert stream is not None
            with stream:
                assert binary.read(name) == stream.read() == path.read_bytes()


def test_external_manifest(pytestconfig: pytest.Config) -> None:
    directory = pytestconfig.getoption("--sample-dir")
    entries = json.loads((ROOT / "external-manifest.json").read_bytes())["samples"]
    assert entries and len({row["path"] for row in entries}) == len(entries)
    for row in entries:
        name = row["path"]
        assert Path(name).name == name and name.endswith(".epub")
        assert row["bytes"] > 0 and len(bytes.fromhex(row["sha256"])) == 32
        if directory is not None:
            data = (directory / name).read_bytes()
            assert (
                len(data) == row["bytes"] and hashlib.sha256(data).hexdigest() == row["sha256"]
            ), name
