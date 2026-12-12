import hashlib
import json
import os
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from zipfile import ZIP_STORED, BadZipFile, ZipFile, ZipInfo

import pytest
from typer.testing import CliRunner

from epubkit.book.archive import (
    check_archive,
    member_digest,
    open_regular,
    path_digest,
    read_bounded,
    read_input,
    write_candidate,
)
from epubkit.book.paths import resolve_resource
from epubkit.cli import app, read_request
from epubkit.jsonio import load_json
from epubkit.models import EPUBError
from epubkit.validation import supported_epubcheck, validate


def test_small_input(tmp_path: Path) -> None:
    path = tmp_path / "small"
    data = b"small"
    path.write_bytes(data)
    expected = hashlib.sha256(data).hexdigest()
    assert read_input(str(path), expected, 32 * 1024**2, "Input") == (path, data)
    with pytest.raises(EPUBError, match="exceeds byte limit"):
        read_input(str(path), expected, 4, "Input")
    for code in ("STALE_SOURCE", "STALE_IMAGE", "STALE_FONT"):
        with pytest.raises(EPUBError, match="digest differs") as failure:
            read_input(str(path), "0" * 64, 32 * 1024**2, "Input", stale_code=code)
        assert failure.value.code == code
        assert failure.value.details == {"expected": "0" * 64, "actual": expected}
        assert path.read_bytes() == data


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
    for repairable in (False, True):
        with ZipFile(path) as archive, pytest.raises(EPUBError) as error:
            check_archive(archive, repairable=repairable)
        assert error.value.code == "INVALID_MIMETYPE"


@pytest.mark.parametrize(
    ("severity", "returncode", "accepted"),
    [
        ("WARNING", 0, True),
        ("INFO", 0, True),
        ("USAGE", 0, True),
        ("HINT", 0, True),
        ("ERROR", 0, False),
        ("FATAL", 0, False),
        ("UNKNOWN", 0, False),
        ("WARNING", 1, False),
        ("INFO", -9, False),
        (None, 0, True),
        (None, 1, False),
    ],
)
def test_validator_severity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    severity: str | None,
    returncode: int,
    accepted: bool,
) -> None:
    candidate = tmp_path / "candidate.epub"
    candidate.write_bytes(b"candidate")
    monkeypatch.setattr("epubkit.validation.shutil.which", lambda name: "/test/epubcheck")

    def run(args: list[str], **kwargs: object) -> CompletedProcess[str]:
        Path(args[2]).write_text(
            json.dumps(
                {
                    "checker": {"checkerVersion": "5.4.0"},
                    "messages": [] if severity is None else [{"severity": severity}],
                }
            )
        )
        return CompletedProcess(args, returncode)

    monkeypatch.setattr("epubkit.validation.subprocess.run", run)
    actual, report = validate(candidate)
    assert actual is accepted
    assert report["exit_code"] == returncode


@pytest.mark.parametrize(
    ("version", "supported"),
    [
        ("5.3.0", False),
        ("5.4.0", True),
        ("5.4.1", True),
        ("6.0.0", True),
        ("5.5.0-beta1", False),
        ("unknown", False),
        (None, False),
    ],
)
def test_validator_version_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str | None, supported: bool
) -> None:
    candidate = tmp_path / "candidate.epub"
    candidate.write_bytes(b"candidate")
    monkeypatch.setattr("epubkit.validation.shutil.which", lambda name: "/test/epubcheck")

    def run(args: list[str], **kwargs: object) -> CompletedProcess[str]:
        Path(args[2]).write_text(
            json.dumps({"checker": {"checkerVersion": version}, "messages": []})
        )
        return CompletedProcess(args, 0)

    monkeypatch.setattr("epubkit.validation.subprocess.run", run)
    if supported:
        accepted, _ = validate(candidate)
        assert accepted
    else:
        with pytest.raises(EPUBError) as error:
            validate(candidate)
        assert error.value.code == "VALIDATOR_VERSION"
    if version is not None:
        assert supported_epubcheck(f"EPUBCheck v{version}") is supported


def test_schema_failure_reports_index_without_echoing_payload(tmp_path: Path) -> None:
    request = tmp_path / "request.json"
    request.write_text(
        json.dumps(
            {
                "source": "book.epub",
                "output": "out.epub",
                "source_sha256": "0" * 64,
                "operations": [
                    {
                        "operation": "metadata.replace",
                        "field": "title",
                        "expected": "Old",
                        "value": "New",
                    },
                    {
                        "operation": "metadata.replace",
                        "field": "title",
                        "expected": "Old",
                        "value": {"private": "SENSITIVE_INPUT"},
                    },
                ],
            }
        )
    )
    result = CliRunner().invoke(app, ["execute", str(request)])
    assert result.exit_code == 1
    assert "SENSITIVE_INPUT" not in result.output
    payload = json.loads(result.output)
    assert payload["error"]["code"] == "INVALID_INPUT"
    assert payload["details"]["operation_index"] == 1
    assert payload["details"]["issues"][0]["loc"][-1] == "value"


@pytest.mark.parametrize(
    "failure", ["timeout", "missing", "malformed", "message-shape", "report-shape"]
)
def test_validator_failure_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    candidate = tmp_path / "candidate.epub"
    candidate.write_bytes(b"candidate")
    before = path_digest(candidate)
    monkeypatch.setattr("epubkit.validation.shutil.which", lambda name: "/test/epubcheck")

    def run(args: list[str], **kwargs: object) -> CompletedProcess[str]:
        if failure == "timeout":
            raise TimeoutExpired(args, 180)
        if failure == "malformed":
            Path(args[2]).write_text("{")
        elif failure == "message-shape":
            Path(args[2]).write_text(
                json.dumps({"checker": {"checkerVersion": "5.4.0"}, "messages": [{}]})
            )
        elif failure == "report-shape":
            Path(args[2]).write_text(json.dumps({"messages": {}}))
        return CompletedProcess(args, -9)

    monkeypatch.setattr("epubkit.validation.subprocess.run", run)
    with pytest.raises(EPUBError) as error:
        validate(candidate)
    assert error.value.code == "VALIDATOR_FAILED"
    assert path_digest(candidate) == before


def test_legacy_mimetype_diagnostic_preserves_rejection(tmp_path: Path) -> None:
    source = tmp_path / "bad.epub"
    with ZipFile(source, "w") as archive:
        archive.writestr("mimetype", b"incorrect", compress_type=ZIP_STORED)
    with ZipFile(source) as archive, pytest.raises(EPUBError) as failure:
        check_archive(archive, repairable=True)
    assert failure.value.code == "INVALID_MIMETYPE"
    details = failure.value.details
    assert details is not None
    assert details["resource"] == "mimetype"
    assert details["stage"] == "container"
    assert "strict_issue" in details


@pytest.mark.parametrize(
    "data",
    [
        b'{"source":"old.epub","source":"new.epub"}',
        b'{"source":"book.epub","operation":NaN}',
        b'{"source":"book.epub","limit":1e999}',
        b'{"source":"\\ud800.epub"}',
        b'{"source":"book.epub","nested":{"key":1,"key":2}}',
        b'{"nested":' + b"[" * 2000 + b"0" + b"]" * 2000 + b"}",
    ],
)
def test_ambiguous_json_rejected(tmp_path: Path, data: bytes) -> None:
    request = tmp_path / "request.json"
    request.write_bytes(data)
    result = CliRunner().invoke(app, ["query", str(request)])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["code"] == "INVALID_INPUT"


@pytest.mark.parametrize(
    "href", ["%01/../chapter.xhtml", "%7F/../chapter.xhtml", "chapter.xhtml/."]
)
def test_invalid_uri_before_normalization(href: str) -> None:
    with pytest.raises(EPUBError, match="Cannot resolve"):
        resolve_resource("OPS/book.opf", href)


def test_candidate_limits_before_writing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candidate = tmp_path / "candidate.epub"
    monkeypatch.setattr("epubkit.book.archive.MAX_TOTAL_BYTES", 25)
    with pytest.raises(EPUBError, match="Candidate archive exceeds"):
        write_candidate(None, candidate, {}, additions={"large.txt": b"x" * 6})
    assert not candidate.exists()
    with pytest.raises(EPUBError, match="collides"):
        write_candidate(None, candidate, {}, additions={"mimetype": b""})
    assert not candidate.exists()


@pytest.mark.parametrize("counts", [{"nError": 1}, {"nFatal": 1}])
def test_validator_summary_cannot_hide_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, counts: dict
) -> None:
    candidate = tmp_path / "candidate.epub"
    candidate.write_bytes(b"candidate")
    monkeypatch.setattr("epubkit.validation.shutil.which", lambda name: "/test/epubcheck")

    def run(args: list[str], **kwargs: object) -> CompletedProcess[str]:
        Path(args[2]).write_text(
            json.dumps({"checker": {"checkerVersion": "5.4.0", **counts}, "messages": []})
        )
        return CompletedProcess(args, 0)

    monkeypatch.setattr("epubkit.validation.subprocess.run", run)
    accepted, _ = validate(candidate)
    assert not accepted


@pytest.mark.parametrize("offset", [14, 18, 22])
def test_mimetype_local_fields_must_match(tmp_path: Path, offset: int) -> None:
    path = tmp_path / "book.epub"
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
    data = bytearray(path.read_bytes())
    data[offset] ^= 1
    path.write_bytes(data)
    for repairable in (False, True):
        with ZipFile(path) as archive, pytest.raises(EPUBError, match="local mimetype"):
            check_archive(archive, repairable=repairable)


def test_candidate_path_conflict_before_writing(tmp_path: Path) -> None:
    candidate = tmp_path / "candidate.epub"
    with pytest.raises(EPUBError, match="File and directory"):
        write_candidate(None, candidate, {}, additions={"a": b"x", "a/b": b"y"})
    assert not candidate.exists()


@pytest.mark.parametrize(
    "data",
    [
        r'"\ud800"',
        r'{"\ud800":1}',
        r'[[["\udfff"]]]',
        r'[{"a":["\ud800"]}]',
        "[1e400]",
        '[{"a":1,"a":2}]',
    ],
)
def test_json_hooks_reject_invalid_values(data: str) -> None:
    with pytest.raises(ValueError):
        load_json(data)


def test_json_hooks_keep_contract_types() -> None:
    assert load_json(rb'[{}, [], null, true, {"a":[1,1.5,"\ud83d\udc31"]}]') == [
        {},
        [],
        None,
        True,
        {"a": [1, 1.5, "🐱"]},
    ]


def test_member_digest_rejects_mismatched_compression(tmp_path: Path) -> None:
    path = tmp_path / "mismatch.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("chapter.xhtml", b"body")
    data = bytearray(path.read_bytes())
    data[8:10] = b"\x08\x00"
    path.write_bytes(data)
    with ZipFile(path) as archive, pytest.raises(BadZipFile):
        member_digest(archive, "chapter.xhtml")


@pytest.mark.parametrize("command", ["query", "execute"])
def test_missing_operation_uses_default_schema(tmp_path: Path, command: str) -> None:
    request = tmp_path / "request.json"
    for payload in ({}, {"operation": None}):
        request.write_text(json.dumps(payload))
        result = CliRunner().invoke(app, [command, str(request)])
        assert result.exit_code == 1
        assert ("details" in json.loads(result.stdout)) == ("operation" not in payload)
