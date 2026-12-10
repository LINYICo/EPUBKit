import os
import stat
from collections.abc import Callable
from fcntl import LOCK_EX, LOCK_NB, flock
from pathlib import Path

from epubkit.book.archive import (
    digest,
    open_regular,
    path_digest,
    require_source_digest,
)
from epubkit.models import EditResult, EPUBError
from epubkit.validation import compare_existing_errors, validate


def output_path(
    value: str, overwrite_sha256: str | None = None, *, suffix: str = ".epub"
) -> Path:
    raw = Path(value).absolute()
    if not raw.parent.is_dir():
        raise EPUBError("INVALID_OUTPUT", "Output directory does not exist")
    output = raw.parent.resolve(strict=True) / raw.name
    if output.is_symlink() or (overwrite_sha256 is None and output.exists()):
        raise EPUBError(
            "OUTPUT_CONFLICT",
            "Output must be a new file or explicitly authorized regular file",
        )
    if overwrite_sha256 is not None:
        if not output.is_file():
            raise EPUBError("STALE_OUTPUT", "Authorized output digest differs")
        require_source_digest(
            overwrite_sha256,
            path_digest(output),
            "Authorized output digest differs",
            stale_code="STALE_OUTPUT",
        )
    if output.suffix.lower() != suffix:
        raise EPUBError("INVALID_OUTPUT", f"Output must have a {suffix} extension")

    return output


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def validate_and_publish(
    candidate: Path,
    output: Path,
    verify_inputs: Callable[[], None],
    expected_digest: str | None = None,
    *,
    overwrite_sha256: str | None = None,
    baseline_source: Path | None = None,
) -> dict[str, object]:
    candidate_digest = path_digest(candidate)
    if expected_digest is not None:
        require_source_digest(
            expected_digest,
            candidate_digest,
            "Candidate digest differs from approved preview",
            stale_code="STALE_CANDIDATE",
        )
    accepted, report = validate(candidate)
    if not accepted:
        if baseline_source is None:
            raise EPUBError(
                "VALIDATION_FAILED", "Candidate did not pass EPUBCheck", report
            )
        verify_inputs()
        baseline_accepted, baseline = validate(baseline_source)
        if baseline_accepted:
            raise EPUBError(
                "VALIDATION_FAILED", "Candidate introduced validation errors", report
            )
        report = compare_existing_errors(baseline_source, candidate, baseline, report)
    verify_inputs()
    directory_fd = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        candidate_fd = os.open(
            candidate.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
    except BaseException:
        os.close(directory_fd)
        raise
    try:
        with open_regular(candidate) as candidate_stream:
            require_source_digest(
                candidate_digest,
                digest(candidate_stream),
                "Candidate changed before publication",
                stale_code="STALE_CANDIDATE",
            )
            os.fsync(candidate_stream.fileno())
            info = os.fstat(candidate_stream.fileno())
            current = os.stat(
                candidate.name, dir_fd=candidate_fd, follow_symlinks=False
            )
            if (info.st_dev, info.st_ino) != (current.st_dev, current.st_ino):
                raise EPUBError("STALE_CANDIDATE", "Candidate identity changed")
            if overwrite_sha256 is None:
                try:
                    os.link(
                        candidate.name,
                        output.name,
                        src_dir_fd=candidate_fd,
                        dst_dir_fd=directory_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError as exc:
                    raise EPUBError("OUTPUT_CONFLICT", "Output already exists") from exc
            else:
                fd = os.open(
                    output.name,
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                    dir_fd=directory_fd,
                )
                with os.fdopen(fd, "rb") as destination:
                    original = os.fstat(destination.fileno())
                    if not stat.S_ISREG(original.st_mode):
                        raise EPUBError(
                            "STALE_OUTPUT", "Authorized output is not regular"
                        )
                    try:
                        flock(destination.fileno(), LOCK_EX | LOCK_NB)
                    except BlockingIOError as exc:
                        raise EPUBError(
                            "OUTPUT_BUSY", "Authorized output is locked"
                        ) from exc
                    require_source_digest(
                        overwrite_sha256,
                        digest(destination),
                        "Authorized output digest differs",
                        stale_code="STALE_OUTPUT",
                    )
                    actual = os.stat(
                        output.name, dir_fd=directory_fd, follow_symlinks=False
                    )
                    if (original.st_dev, original.st_ino) != (
                        actual.st_dev,
                        actual.st_ino,
                    ):
                        raise EPUBError(
                            "STALE_OUTPUT", "Authorized output identity changed"
                        )
                    os.replace(
                        candidate.name,
                        output.name,
                        src_dir_fd=candidate_fd,
                        dst_dir_fd=directory_fd,
                    )
            try:
                os.fsync(directory_fd)
            except OSError as exc:
                report["durability_issue"] = (
                    f"Published, but destination directory sync failed: {exc}"
                )
    finally:
        os.close(candidate_fd)
        os.close(directory_fd)
    report["output_sha256"] = candidate_digest
    return report


def mark_published(result: EditResult, report: dict[str, object]) -> EditResult:
    result.validation = report
    result.validated = not bool(report.get("baseline_errors_preserved"))
    result.published = True
    result.output_sha256 = str(report["output_sha256"])
    return result
