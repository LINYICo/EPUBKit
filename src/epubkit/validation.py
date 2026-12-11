import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from zipfile import ZipFile

from epubkit.book.archive import has_member, member_digest, open_regular, read_bounded
from epubkit.jsonio import load_json
from epubkit.models import EPUBError

EPUBCHECK_MIN_VERSION = "5.4.0"
EPUBCHECK_POLICY = "latest"
MAX_REPORT_BYTES = 32 * 1024**2
EPUBCHECK_VERSION = re.compile(r"(?:EPUBCheck v?)?(\d+)\.(\d+)\.(\d+)")


def supported_epubcheck(version: object) -> bool:
    if not isinstance(version, str):
        return False
    match = EPUBCHECK_VERSION.fullmatch(version.strip())
    return match is not None and tuple(map(int, match.groups())) >= tuple(
        map(int, EPUBCHECK_MIN_VERSION.split("."))
    )


def detected_epubcheck_version(output: str) -> str | None:
    candidates = [
        line.strip()
        for line in output.splitlines()
        if EPUBCHECK_VERSION.fullmatch(line.strip())
        or re.match(r"EPUBCheck\s+v?\d", line.strip())
    ]
    if len(candidates) == 1 and supported_epubcheck(candidates[0]):
        return candidates[0]
    return None


def validate(path: Path) -> tuple[bool, dict[str, object]]:
    with open_regular(path):
        pass
    command = shutil.which("epubcheck")
    if command is None:
        raise EPUBError("ENV_NOT_READY", "EPUBCheck is not installed")
    with TemporaryDirectory() as temporary:
        report_path = Path(temporary) / "report.json"
        try:
            process = subprocess.run(
                [command, "--json", str(report_path), str(path.resolve())],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=180,
                check=False,
            )
            with open_regular(report_path) as stream:
                report: Any = load_json(
                    read_bounded(stream, MAX_REPORT_BYTES, "Validation report")
                )
        except (EPUBError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise EPUBError(
                "VALIDATOR_FAILED", "EPUBCheck did not return a valid report"
            ) from exc
        if not isinstance(report, dict) or not isinstance(report.get("messages"), list):
            raise EPUBError("VALIDATOR_FAILED", "Unexpected EPUBCheck report format")
        checker = report.get("checker")
        actual = checker.get("checkerVersion") if isinstance(checker, dict) else None
        if not supported_epubcheck(actual):
            raise EPUBError(
                "VALIDATOR_VERSION",
                f"Use the latest stable EPUBCheck (minimum {EPUBCHECK_MIN_VERSION})",
                {"actual": actual},
            )
        messages = report["messages"]
        if any(
            not isinstance(message, dict)
            or not isinstance(message.get("severity"), str)
            for message in messages
        ):
            raise EPUBError("VALIDATOR_FAILED", "Malformed EPUBCheck messages")
        counts = (
            [checker[key] for key in ("nError", "nFatal") if key in checker]
            if isinstance(checker, dict)
            else []
        )
        if any(type(count) is not int or count < 0 for count in counts):
            raise EPUBError("VALIDATOR_FAILED", "Malformed EPUBCheck error counts")
        accepted = (
            process.returncode == 0
            and not any(counts)
            and not any(
                message["severity"].lower() not in {"info", "warning", "usage", "hint"}
                for message in messages
            )
        )
        return accepted, {"exit_code": process.returncode, "report": report}


def existing_error_keys(
    report: dict[str, object],
) -> tuple[str, Counter[str], set[str]]:
    payload = report.get("report")
    if report.get("exit_code") != 1 or not isinstance(payload, dict):
        raise EPUBError(
            "VALIDATION_FAILED", "Cannot compare nonstandard validator failure"
        )
    checker = payload.get("checker")
    version = checker.get("checkerVersion") if isinstance(checker, dict) else None
    if not isinstance(version, str) or not version:
        raise EPUBError("VALIDATION_FAILED", "Validator version is unavailable")
    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise EPUBError("VALIDATION_FAILED", "Cannot compare validator diagnostics")
    keys: Counter[str] = Counter()
    paths: set[str] = set()
    for message in messages:
        if not isinstance(message, dict):
            raise EPUBError("VALIDATION_FAILED", "Malformed diagnostic")
        severity = str(message.get("severity", "")).lower()
        if severity in {"info", "warning", "usage", "hint"}:
            continue
        locations = message.get("locations")
        if (
            severity != "error"
            or not isinstance(message.get("ID"), str)
            or not isinstance(message.get("message"), str)
            or not isinstance(locations, list)
            or not locations
            or message.get("additionalLocations", 0) != 0
        ):
            raise EPUBError(
                "VALIDATION_FAILED",
                "Diagnostic cannot be safely matched to an existing error",
            )
        for location in locations:
            if (
                not isinstance(location, dict)
                or not isinstance(location.get("path"), str)
                or not location["path"]
                or not isinstance(location.get("line"), int)
                or not isinstance(location.get("column"), int)
                or location["line"] < 1
                or location["column"] < 1
            ):
                raise EPUBError(
                    "VALIDATION_FAILED", "Diagnostic location cannot be matched"
                )
            paths.add(location["path"])
        keys[json.dumps(message, sort_keys=True, ensure_ascii=False)] += 1
    if not keys:
        raise EPUBError("VALIDATION_FAILED", "No comparable error diagnostics")
    return version, keys, paths


def compare_existing_errors(
    source: Path,
    candidate: Path,
    baseline: dict[str, object],
    report: dict[str, object],
) -> dict[str, object]:
    old_version, old_keys, _ = existing_error_keys(baseline)
    new_version, new_keys, paths = existing_error_keys(report)
    if old_version != new_version or new_keys - old_keys:
        raise EPUBError(
            "VALIDATION_FAILED", "Candidate has new or changed diagnostics", report
        )
    with (
        open_regular(source) as source_stream,
        open_regular(candidate) as candidate_stream,
        ZipFile(source_stream) as original,
        ZipFile(candidate_stream) as changed,
    ):
        for path in paths:
            if (
                not has_member(original, path)
                or not has_member(changed, path)
                or original.getinfo(path).is_dir()
                or changed.getinfo(path).is_dir()
                or member_digest(original, path) != member_digest(changed, path)
            ):
                raise EPUBError(
                    "VALIDATION_FAILED",
                    "Existing error refers to changed or unknown resource",
                    report,
                )
    return {**report, "baseline_errors_preserved": True, "baseline": baseline}
