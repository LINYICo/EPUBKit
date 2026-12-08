import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from epubkit.book.archive import check_archive, digest, path_digest, write_candidate
from epubkit.book.package import Package
from epubkit.models import EditRequest, EditResult, EPUBError
from epubkit.validation import validate


def execute(request: EditRequest) -> EditResult:
    source = Path(request.source).resolve(strict=True)
    output = Path(request.output).absolute()
    if output.exists() or output.is_symlink() or output == source:
        raise EPUBError("OUTPUT_CONFLICT", "Output must be a new file")
    if output.suffix.lower() != ".epub":
        raise EPUBError("INVALID_OUTPUT", "Output must have an .epub extension")
    if not output.parent.is_dir():
        raise EPUBError("INVALID_OUTPUT", "Output directory does not exist")

    with source.open("rb") as stream:
        if digest(stream) != request.source_sha256:
            raise EPUBError("STALE_SOURCE", "Source SHA-256 differs from request")
        with ZipFile(stream) as archive:
            check_archive(archive)
            package = Package(archive)
            if package.protected:
                raise EPUBError("PROTECTED_BOOK", "Signed or encrypted book is not editable yet")
            changes = []
            for operation in request.operations:
                change = package.replace(operation)
                if change is not None:
                    changes.append(change)
            if not changes:
                if path_digest(source) != request.source_sha256:
                    raise EPUBError("STALE_SOURCE", "Source changed during execution")
                return EditResult(
                    path=str(source), version=package.version,
                    changed=False, changes=[], validated=False,
                )

            data, modified = package.serialize_changed()
            if modified is not None:
                changes.append(modified)
            with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as temporary:
                candidate = Path(temporary) / "candidate.epub"
                write_candidate(archive, candidate, package.path, data)
                candidate_digest = path_digest(candidate)
                accepted, report = validate(candidate)
                if not accepted:
                    raise EPUBError("VALIDATION_FAILED", "Candidate did not pass EPUBCheck", report)
                if path_digest(candidate) != candidate_digest:
                    raise EPUBError("STALE_CANDIDATE", "Candidate changed during validation")
                if path_digest(source) != request.source_sha256:
                    raise EPUBError("STALE_SOURCE", "Source changed during execution")
                with candidate.open("rb") as candidate_stream:
                    os.fsync(candidate_stream.fileno())
                try:
                    os.link(candidate, output)
                except FileExistsError as exc:
                    raise EPUBError("OUTPUT_CONFLICT", "Output already exists") from exc
                return EditResult(
                    path=str(output), version=package.version, changed=True,
                    changes=changes, validated=True, validation=report,
                )
