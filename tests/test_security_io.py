import hashlib
import json
import os
from pathlib import Path
from subprocess import CompletedProcess
from zipfile import ZIP_STORED, ZipFile, ZipInfo

import pytest

from epubkit.book.archive import (
    check_archive,
    open_regular,
    path_digest,
    read_bounded,
    read_input,
)
from epubkit.cli import read_request
from epubkit.models import EPUBError
from epubkit.validation import validate


def test_small_input(tmp_path: Path) -> None:
    path = tmp_path / "small"
    data = b"small"
    path.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert read_input(str(path), expected, 32 * 1024**2, "Input") == (path, data)
    with pytest.raises(EPUBError, match="exceeds byte limit"):
        read_input(str(path), expected, 4, "Input")
    with pytest.raises(EPUBError, match="digest differs"):
        read_input(str(path), "0" * 64, 32 * 1024**2, "Input")


def test_fifo_rejected(tmp_path: Path) -> None:
    path = tmp_path / "fifo"
    os.mkfifo(path)
    for operation in (path_digest, read_request):
        with pytest.raises(EPUBError, match="regular file"):
            operation(path)
    with pytest.raises(EPUBError, match="regular file"):
        read_input(str(path), "0" * 64, 1024, "Input")


def test_bounded_request(tmp_path: Path) -> None:
    path = tmp_path / "request.json"
    with path.open("wb") as stream:
        stream.truncate(32 * 1024**2 + 1)
    with pytest.raises(EPUBError, match="exceeds byte limit"):
        read_request(path)


def test_partial_stream_read(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"012345")
    with open_regular(path) as stream:
        stream.seek(2)
        with pytest.raises(EPUBError, match="changed during read"):
            read_bounded(stream, 32, "Input")


def test_special_zip_member(tmp_path: Path) -> None:
    path = tmp_path / "special.epub"
    info = ZipInfo("fifo")
    info.create_system = 3
    info.external_attr = 0o010600 << 16
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr(info, b"")
    with ZipFile(path) as archive, pytest.raises(EPUBError, match="special ZIP member"):
        check_archive(archive)


def test_mimetype_local_compression(tmp_path: Path) -> None:
    path = tmp_path / "invalid.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
    data = bytearray(path.read_bytes())
    data[8:10] = b"\x08\x00"
    path.write_bytes(data)
    with ZipFile(path) as archive, pytest.raises(EPUBError, match="local mimetype"):
        check_archive(archive)


@pytest.mark.parametrize(
    ("severity", "accepted"),
    [
        ("WARNING", True),
        ("INFO", True),
        ("ERROR", False),
        ("FATAL", False),
        ("UNKNOWN", False),
    ],
)
def test_validator_severity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    severity: str,
    accepted: bool,
) -> None:
    candidate = tmp_path / "candidate.epub"
    candidate.write_bytes(b"candidate")
    monkeypatch.setattr(
        "epubkit.validation.shutil.which", lambda name: "/test/epubcheck"
    )

    def run(args: list[str], **kwargs: object) -> CompletedProcess[str]:
        Path(args[2]).write_text(
            json.dumps(
                {
                    "checker": {"checkerVersion": "5.3.0"},
                    "messages": [{"severity": severity}],
                }
            )
        )
        return CompletedProcess(args, 0)

    monkeypatch.setattr("epubkit.validation.subprocess.run", run)
    actual, _ = validate(candidate)
    assert actual is accepted


def test_validator_rejects_different_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    candidate = tmp_path / "candidate.epub"
    candidate.write_bytes(b"candidate")
    monkeypatch.setattr(
        "epubkit.validation.shutil.which", lambda name: "/test/epubcheck"
    )

    def run(args: list[str], **kwargs: object) -> CompletedProcess[str]:
        Path(args[2]).write_text(
            json.dumps({"checker": {"checkerVersion": "5.4.0"}, "messages": []})
        )
        return CompletedProcess(args, 0)

    monkeypatch.setattr("epubkit.validation.subprocess.run", run)
    with pytest.raises(EPUBError) as error:
        validate(candidate)
    assert error.value.code == "VALIDATOR_VERSION"
