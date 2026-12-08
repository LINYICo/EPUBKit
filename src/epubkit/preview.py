import hashlib
import os
import stat
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from time import time
from uuid import uuid4

from epubkit.book.archive import path_digest, read_bounded
from epubkit.models import (
    CreateRequest,
    EditRequest,
    EditResult,
    EPUBError,
    InputFingerprint,
    PreviewAction,
    PreviewInfo,
    PreviewManifest,
    PreviewRecover,
)
from epubkit.transaction import output_path, sync_directory, validate_and_publish
from epubkit.validation import validate

TTL_SECONDS = 3600
MAX_MANIFEST_BYTES = 32 * 1024**2


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def preview_directory(output: Path, token: str) -> Path:
    return output.parent / (".epubkit-preview-" + token)


def cleanup(directory: Path) -> None:
    for name in ("candidate.epub", "manifest.json"):
        (directory / name).unlink(missing_ok=True)
    directory.rmdir()
    sync_directory(directory.parent)


def cleanup_after_failure(directory: Path, error: BaseException) -> None:
    try:
        cleanup(directory)
    except OSError as exc:
        error.add_note(f"Preview cleanup incomplete: {directory}: {exc}")


def store_preview(
    candidate: Path,
    result: EditResult,
    plan: EditRequest | CreateRequest,
    inputs: list[tuple[Path, str]],
) -> EditResult:
    overwrite = (
        plan.source_sha256
        if isinstance(plan, EditRequest) and plan.overwrite_source
        else None
    )
    baseline = (
        str(Path(plan.source).absolute())
        if isinstance(plan, EditRequest) and plan.allow_existing_errors
        else None
    )
    output = output_path(result.path, overwrite)
    token = uuid4().hex
    directory = preview_directory(output, token)
    stored = directory / "candidate.epub"
    manifest = PreviewManifest(
        token=token,
        plan_sha256=sha256(plan.model_dump_json().encode()),
        candidate_sha256=path_digest(candidate),
        expires_at=int(time()) + TTL_SECONDS,
        inputs=[
            InputFingerprint(path=str(path), sha256=expected)
            for path, expected in dict.fromkeys(inputs)
        ],
        result=result,
        overwrite_sha256=overwrite,
        baseline_source=baseline,
    )
    data = manifest.model_dump_json().encode()
    if len(data) > MAX_MANIFEST_BYTES:
        raise EPUBError("RESOURCE_LIMIT", "Preview manifest exceeds byte limit")
    directory.mkdir(mode=0o700)
    try:
        os.link(candidate, stored)
        with stored.open("rb") as stream:
            os.fsync(stream.fileno())
        with (directory / "manifest.json").open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        sync_directory(directory)
        sync_directory(directory.parent)
    except BaseException as exc:
        cleanup_after_failure(directory, exc)
        raise
    result.preview = PreviewInfo(
        token=token,
        manifest_sha256=sha256(data),
        candidate_sha256=manifest.candidate_sha256,
        plan_sha256=manifest.plan_sha256,
        expires_at=manifest.expires_at,
        candidate=str(stored),
    )
    return result


def require_private_directory(directory: Path) -> None:
    info = directory.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise EPUBError("INVALID_PREVIEW", "Preview directory is not private")


def action(request: PreviewAction) -> EditResult:
    raw = Path(request.output).absolute()
    output = raw.parent.resolve(strict=True) / raw.name
    directory = preview_directory(output, request.token)
    require_private_directory(directory)
    manifest_path = directory / "manifest.json"
    fd = os.open(manifest_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise EPUBError("INVALID_PREVIEW", "Invalid preview manifest file")
        try:
            flock(stream.fileno(), LOCK_EX | LOCK_NB)
        except BlockingIOError as exc:
            raise EPUBError(
                "PREVIEW_BUSY", "Another process is using the preview"
            ) from exc
        current = manifest_path.lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise EPUBError("INVALID_PREVIEW", "Preview manifest changed")
        data = read_bounded(stream, MAX_MANIFEST_BYTES, "Preview manifest")
        if len(data) > MAX_MANIFEST_BYTES or sha256(data) != request.manifest_sha256:
            raise EPUBError(
                "STALE_PREVIEW", "Preview manifest digest differs from approval"
            )
        manifest = PreviewManifest.model_validate_json(data)
        if (
            manifest.token != request.token
            or manifest.result.path != str(output)
            or not manifest.result.changed
            or manifest.result.validated
            or manifest.result.published
            or manifest.result.preview is not None
        ):
            raise EPUBError("INVALID_PREVIEW", "Preview identity differs from request")
        candidate = directory / "candidate.epub"
        if {item.name for item in directory.iterdir()} - {
            "candidate.epub",
            "manifest.json",
        }:
            raise EPUBError(
                "INVALID_PREVIEW", "Preview directory contains unexpected files"
            )
        if request.operation in {"transaction.abort", "transaction.prune"}:
            if (
                request.operation == "transaction.prune"
                and time() < manifest.expires_at
            ):
                raise EPUBError("ACTIVE_PREVIEW", "Cannot prune an unexpired preview")
            cleanup(directory)
            return EditResult(
                path=str(output),
                version=manifest.result.version,
                changed=False,
                changes=[],
                validated=False,
            )
        try:
            if time() >= manifest.expires_at:
                raise EPUBError("EXPIRED_PREVIEW", "Preview expired")
            output_path(str(output), manifest.overwrite_sha256)
            candidate_info = candidate.lstat()
            if (
                not stat.S_ISREG(candidate_info.st_mode)
                or candidate_info.st_uid != os.getuid()
            ):
                raise EPUBError("INVALID_PREVIEW", "Invalid candidate file")

            def verify_inputs() -> None:
                for item in manifest.inputs:
                    if path_digest(Path(item.path)) != item.sha256:
                        raise EPUBError(
                            "STALE_SOURCE", "Preview input changed after preparation"
                        )

            verify_inputs()
            report = validate_and_publish(
                candidate,
                output,
                verify_inputs,
                manifest.candidate_sha256,
                overwrite_sha256=manifest.overwrite_sha256,
                baseline_source=Path(manifest.baseline_source)
                if manifest.baseline_source
                else None,
            )
            manifest.result.validation = report
            manifest.result.validated = not bool(
                report.get("baseline_errors_preserved")
            )
            manifest.result.published = True
            manifest.result.output_sha256 = manifest.candidate_sha256
        except BaseException as exc:
            cleanup_after_failure(directory, exc)
            raise
        try:
            cleanup(directory)
        except OSError as exc:
            manifest.result.cleanup_issue = (
                f"Published; preview cleanup incomplete: {directory}: {exc}"
            )
        return manifest.result


def recover(request: PreviewRecover) -> EditResult:
    from epubkit.engine import inspect_book

    output = Path(request.output).absolute()
    if output.is_symlink() or path_digest(output) != request.candidate_sha256:
        raise EPUBError("STALE_OUTPUT", "Output does not match approved candidate")
    inspection = inspect_book(output)
    accepted, report = validate(output)
    if path_digest(output) != request.candidate_sha256:
        raise EPUBError("STALE_OUTPUT", "Output changed during recovery verification")
    return EditResult(
        path=str(output),
        version=inspection.version,
        changed=True,
        changes=[],
        validated=accepted,
        published=True,
        validation=report,
        output_sha256=request.candidate_sha256,
    )
