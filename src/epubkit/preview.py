import hashlib
import os
import stat
from collections.abc import Callable
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path
from time import time
from uuid import uuid4
from zipfile import ZipFile

from epubkit import models
from epubkit.book import archive
from epubkit.jsonio import load_json
from epubkit.models import Contract, EPUBError
from epubkit.publication import atomic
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
    atomic.sync_directory(directory.parent)


def cleanup_after_failure(directory: Path, error: BaseException) -> None:
    try:
        cleanup(directory)
    except OSError as exc:
        error.add_note(f"Preview cleanup incomplete: {directory}: {exc}")


def finish_candidate(
    candidate: Path,
    result: models.EditResult,
    plan: Contract,
    inputs: list[tuple[Path, str]],
    verify_inputs: Callable[[], None],
    *,
    prepare: bool,
    structural: bool = True,
) -> models.EditResult:
    edit = plan if isinstance(plan, models.EditRequest) else None
    overwrite = edit.source_sha256 if edit and edit.overwrite_source else None
    baseline = Path(edit.source).absolute() if edit and edit.allow_existing_errors else None
    with ZipFile(candidate) as book:
        archive.check_archive(book)
        if structural:
            from epubkit.book.package import Package
            from epubkit.tools.resources.references import ReferenceScan, check_references

            if edit:
                check_references(Package(book))
            else:
                ReferenceScan(Package(book)).checked(
                    "Imported content contains unresolved references"
                )
    if not prepare:
        return atomic.validate_and_publish(
            candidate,
            Path(result.path),
            result,
            verify_inputs,
            overwrite_sha256=overwrite,
            baseline_source=baseline,
        )
    verify_inputs()
    output = atomic.output_path(result.path, overwrite)
    if edit:
        inputs = [(Path(edit.source).absolute(), edit.source_sha256), *inputs]
    token = uuid4().hex
    directory = preview_directory(output, token)
    stored = directory / "candidate.epub"
    manifest = models.PreviewManifest(
        token=token,
        plan_sha256=sha256(plan.model_dump_json().encode()),
        candidate_sha256=archive.path_digest(candidate),
        expires_at=int(time()) + TTL_SECONDS,
        inputs=[
            models.InputFingerprint(path=str(path), sha256=expected)
            for path, expected in dict.fromkeys(inputs)
        ],
        result=result,
        overwrite_sha256=overwrite,
        baseline_source=str(baseline) if baseline else None,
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
        atomic.sync_directory(directory)
        atomic.sync_directory(directory.parent)
    except BaseException as exc:
        cleanup_after_failure(directory, exc)
        raise
    result.preview = models.PreviewInfo(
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
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise EPUBError("INVALID_PREVIEW", "Preview directory is not private")


def action(request: models.PreviewAction) -> models.EditResult:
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
            raise EPUBError("PREVIEW_BUSY", "Another process is using the preview") from exc
        current = manifest_path.lstat()
        if (current.st_dev, current.st_ino) != (info.st_dev, info.st_ino):
            raise EPUBError("INVALID_PREVIEW", "Preview manifest changed")
        data = archive.read_bounded(stream, MAX_MANIFEST_BYTES, "Preview manifest")
        archive.require_source_digest(
            request.manifest_sha256,
            sha256(data),
            "Preview manifest digest differs from approval",
            stale_code="STALE_PREVIEW",
        )
        manifest = models.PreviewManifest.model_validate(load_json(data.decode("utf-8")))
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
        if {item.name for item in directory.iterdir()} - {"candidate.epub", "manifest.json"}:
            raise EPUBError("INVALID_PREVIEW", "Preview directory contains unexpected files")
        if request.operation in {"transaction.abort", "transaction.prune"}:
            if request.operation == "transaction.prune" and time() < manifest.expires_at:
                raise EPUBError("ACTIVE_PREVIEW", "Cannot prune an unexpired preview")
            cleanup(directory)
            return models.EditResult(
                path=str(output),
                version=manifest.result.version,
                changed=False,
                changes=[],
                validated=False,
            )
        try:
            if time() >= manifest.expires_at:
                raise EPUBError("EXPIRED_PREVIEW", "Preview expired")
            atomic.output_path(str(output), manifest.overwrite_sha256)
            candidate_info = candidate.lstat()
            if not stat.S_ISREG(candidate_info.st_mode) or candidate_info.st_uid != os.getuid():
                raise EPUBError("INVALID_PREVIEW", "Invalid candidate file")

            def verify_inputs() -> None:
                archive.verify_input_digests(
                    ((Path(item.path), item.sha256) for item in manifest.inputs),
                    "Preview input changed after preparation",
                )

            verify_inputs()
            atomic.validate_and_publish(
                candidate,
                output,
                manifest.result,
                verify_inputs,
                manifest.candidate_sha256,
                overwrite_sha256=manifest.overwrite_sha256,
                baseline_source=Path(manifest.baseline_source)
                if manifest.baseline_source
                else None,
            )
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


def recover(request: models.PreviewRecover) -> models.EditResult:
    from epubkit.engine import inspect_book

    output = Path(request.output).absolute()
    if output.is_symlink():
        raise EPUBError("STALE_OUTPUT", "Output does not match approved candidate")
    archive.require_source_digest(
        request.candidate_sha256,
        archive.path_digest(output),
        "Output does not match approved candidate",
        stale_code="STALE_OUTPUT",
    )
    inspection = inspect_book(output)
    accepted, report = validate(output)
    archive.require_source_digest(
        request.candidate_sha256,
        archive.path_digest(output),
        "Output changed during recovery verification",
        stale_code="STALE_OUTPUT",
    )
    return models.EditResult(
        path=str(output),
        version=inspection.version,
        changed=True,
        changes=[],
        validated=accepted,
        published=True,
        validation=report,
        output_sha256=request.candidate_sha256,
    )
