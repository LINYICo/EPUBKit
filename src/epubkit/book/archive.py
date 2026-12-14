import hashlib
import os
import stat
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from copy import copy
from io import BufferedReader, BytesIO
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory
from typing import IO
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from epubkit.models import EPUBError
from epubkit.models.base import reject_if

MIMETYPE = b"application/epub+zip"
MAX_ENTRIES = 100_000
MAX_TOTAL_BYTES = 4 * 1024**3
MAX_XML_BYTES = 32 * 1024**2
MAX_STAGED_BYTES = 128 * 1024**2


def digest(stream: BufferedReader) -> str:
    stream.seek(0)
    result = hashlib.file_digest(stream, "sha256").hexdigest()
    stream.seek(0)
    return result


def open_regular(path: Path) -> BufferedReader:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise EPUBError("INVALID_INPUT", "Expected a regular file")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def path_digest(path: Path) -> str:
    with open_regular(path) as stream:
        return digest(stream)


def require_source_digest(
    expected: str, actual: str, message: str, *, stale_code: str = "STALE_SOURCE"
) -> None:
    if expected != actual:
        raise EPUBError(stale_code, message, {"expected": expected, "actual": actual})


def verify_input_digests(inputs: Iterable[tuple[Path, str]], message: str) -> None:
    for path, expected in dict.fromkeys(inputs):
        require_source_digest(expected, path_digest(path), message)


def check_name(name: str) -> None:
    parts = name.removesuffix("/").split("/")
    if (
        not name
        or "\\" in name
        or "\x00" in name
        or len(name) > 4096
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise EPUBError("UNSAFE_PATH", f"Unsafe ZIP member: {name}")


def check_member_paths(names: set[str]) -> None:
    files = {name for name in names if not name.endswith("/")}
    for name in names:
        path = name.removesuffix("/")
        if name.endswith("/") and path in files:
            raise EPUBError("UNSAFE_PATH", "File and directory member collision")
        while path := path.rpartition("/")[0]:
            reject_if(path in files, "UNSAFE_PATH", "File and directory member collision")


def check_archive(archive: ZipFile, *, repairable: bool = False) -> str | None:
    infos = archive.infolist()
    reject_if(not infos or len(infos) > MAX_ENTRIES, "ARCHIVE_LIMIT", "Invalid ZIP member count")
    names = set()
    total = 0
    for info in infos:
        check_name(info.orig_filename)
        if info.filename in names or info.orig_filename != info.filename:
            raise EPUBError("DUPLICATE_MEMBER", "Duplicate or ambiguous ZIP member")
        names.add(info.filename)
        total += info.file_size
        reject_if(total > MAX_TOTAL_BYTES, "ARCHIVE_LIMIT", "Expanded archive exceeds limit")
        mode = stat.S_IFMT(info.external_attr >> 16) if info.create_system == 3 else 0
        if (
            info.flag_bits & 1
            or stat.S_ISLNK(info.external_attr >> 16)
            or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
        ):
            raise EPUBError("UNSUPPORTED_ARCHIVE", "Encrypted or special ZIP member")
        if info.compress_type not in (ZIP_STORED, ZIP_DEFLATED):
            raise EPUBError("UNSUPPORTED_ARCHIVE", "Unsupported compression")
    check_member_paths(names)
    try:
        check_mimetype(archive, infos)
    except EPUBError as exc:
        if exc.code != "INVALID_MIMETYPE":
            raise
        exc.details = {"resource": "mimetype", "stage": "container", "reason": str(exc)}
        if not repairable:
            raise
        try:
            check_repairable_mimetype(archive, infos)
        except EPUBError as repair_error:
            repair_error.details = {
                "resource": "mimetype",
                "stage": "container",
                "reason": str(repair_error),
                "strict_issue": str(exc),
            }
            raise
        return str(exc)
    return None


def check_mimetype(archive: ZipFile, infos: list[ZipInfo]) -> None:
    first = infos[0]
    if (
        first.filename != "mimetype"
        or first.header_offset != 0
        or first.compress_type != ZIP_STORED
        or first.file_size != len(MIMETYPE)
        or first.extra
    ):
        raise EPUBError("INVALID_MIMETYPE", "Invalid EPUB mimetype member")
    check_mimetype_header(archive, first, strict=True)


def check_repairable_mimetype(archive: ZipFile, infos: list[ZipInfo]) -> None:
    try:
        mime = archive.getinfo("mimetype")
    except KeyError:
        mime = None
    if mime is None or mime.is_dir() or mime.file_size != len(MIMETYPE):
        raise EPUBError("INVALID_MIMETYPE", "Missing or invalid mimetype content")
    if min(info.header_offset for info in infos) != 0:
        raise EPUBError("INVALID_MIMETYPE", "Archive contains an unsupported prefix")
    check_mimetype_header(archive, mime, strict=False)


def check_mimetype_header(archive: ZipFile, mime: ZipInfo, *, strict: bool) -> None:
    stream = archive.fp
    if stream is None:
        raise EPUBError("INVALID_MIMETYPE", "Archive stream is closed")
    position = stream.tell()
    try:
        stream.seek(mime.header_offset)
        header = stream.read(30)
        if len(header) != 30 or header[:4] != b"PK\x03\x04":
            raise EPUBError("INVALID_MIMETYPE", "Invalid local mimetype header")
        flags, compression = unpack("<HH", header[6:10])
        if strict and (flags != mime.flag_bits or flags & 9 or compression != ZIP_STORED):
            raise EPUBError("INVALID_MIMETYPE", "Invalid local mimetype flags or compression")
        if (strict or not flags & 8) and unpack("<III", header[14:26]) != (
            mime.CRC,
            mime.compress_size,
            mime.file_size,
        ):
            raise EPUBError("INVALID_MIMETYPE", "Inconsistent local mimetype sizes or CRC")
        name_length, extra_length = unpack("<HH", header[26:30])
        if (
            flags != mime.flag_bits
            or flags & 1
            or compression != mime.compress_type
            or name_length != 8
            or (strict and extra_length)
            or stream.read(name_length) != b"mimetype"
            or (not strict and len(stream.read(extra_length)) != extra_length)
        ):
            message = (
                "Invalid local mimetype name or extra field"
                if strict
                else "Inconsistent local mimetype header"
            )
            raise EPUBError("INVALID_MIMETYPE", message)
    finally:
        stream.seek(position)
    reject_if(archive.read(mime) != MIMETYPE, "INVALID_MIMETYPE", "Incorrect mimetype bytes")


def read_bounded(stream: BufferedReader, limit: int, label: str) -> bytes:
    size = os.fstat(stream.fileno()).st_size
    if size < 0 or size > limit:
        raise EPUBError("RESOURCE_LIMIT", f"{label} exceeds byte limit")
    data = stream.read(size + 1)
    if len(data) != size or stream.read(1):
        raise EPUBError("STALE_SOURCE", f"{label} changed during read")
    return data


def read_input(
    path: str, expected: str, limit: int, label: str, *, stale_code: str = "STALE_SOURCE"
) -> tuple[Path, bytes]:
    source = Path(path).absolute()
    with open_regular(source) as stream:
        data = read_bounded(stream, limit, f"{label} source")
    require_source_digest(
        expected,
        hashlib.sha256(data).hexdigest(),
        f"{label} source digest differs from expectation",
        stale_code=stale_code,
    )
    return source, data


def read_xml(archive: ZipFile | ArchiveView, name: str) -> bytes:
    info = archive.getinfo(name)
    if info.file_size > MAX_XML_BYTES:
        raise EPUBError("RESOURCE_LIMIT", f"XML exceeds limit: {name}")
    if isinstance(archive, ArchiveView) and name in archive._data:
        data = archive._data[name]
    else:
        with archive.open(info) as stream:
            data = stream.read(info.file_size + 1)
    if len(data) != info.file_size:
        raise EPUBError("INVALID_ARCHIVE", f"ZIP member size differs: {name}")
    return data


def has_member(archive: ZipFile | ArchiveView, name: str, *, file_only: bool = False) -> bool:
    try:
        info = archive.getinfo(name)
    except KeyError:
        return False
    return not file_only or not info.is_dir()


def member_digest(archive: ZipFile | ArchiveView, name: str) -> str:
    if isinstance(archive, ArchiveView) and name in archive._data:
        return hashlib.sha256(archive._data[name]).hexdigest()
    with archive.open(name) as stream:
        checksum = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            checksum.update(chunk)
        return checksum.hexdigest()


@contextmanager
def candidate_path(output: Path) -> Generator[Path]:
    with TemporaryDirectory(dir=output.parent, prefix=".epubkit-") as directory:
        yield Path(directory) / "candidate.epub"


@contextmanager
def candidate_zip(destination: Path | IO[bytes], *, level: int | None = None) -> Generator[ZipFile]:
    with ZipFile(destination, "w", compression=ZIP_DEFLATED, compresslevel=level) as archive:
        archive.writestr("mimetype", MIMETYPE, compress_type=ZIP_STORED)
        yield archive


def write_member(archive: ZipFile, name: str | ZipInfo, data: bytes) -> None:
    block = 1024**2
    if len(data) <= block:
        archive.writestr(name, data)
        return
    with archive.open(name, "w") as target:
        view = memoryview(data)
        for start in range(0, len(data), block):
            target.write(view[start : start + block])


def write_candidate(
    archive: ZipFile | None,
    candidate: Path,
    overlay: dict[str, bytes],
    renames: dict[str, str] | None = None,
    additions: dict[str, bytes] | None = None,
    deletions: set[str] | None = None,
) -> None:
    view = ArchiveView(archive)
    if archive is not None:
        reject_if(
            len(archive.infolist()) != len(view.namelist()),
            "OUTPUT_CONFLICT",
            "Duplicate candidate resource",
        )
        for item in archive.infolist():
            check_name(item.orig_filename)
    view.apply(overlay, renames or {}, additions or {}, deletions or set())
    view.write(candidate)


class ArchiveView:
    def __init__(self, source: ZipFile | None):
        self.source = source
        self._entries = (
            {info.filename: info for info in source.infolist()} if source is not None else {}
        )
        self.origins: dict[str, str | None] = {}
        self._data: dict[str, bytes] = {}
        self._staged_bytes = 0

    def getinfo(self, name: str) -> ZipInfo:
        return self._entries[name]

    def namelist(self) -> list[str]:
        return list(self._entries)

    def infolist(self) -> list[ZipInfo]:
        return list(self._entries.values())

    def open(self, item: str | ZipInfo) -> IO[bytes]:
        name = item if isinstance(item, str) else item.filename
        if name in self._data:
            return BytesIO(self._data[name])
        origin = self.origins.get(name, name)
        if origin is None or self.source is None:
            raise EPUBError("INVALID_ARCHIVE", "Missing staged bytes")
        return self.source.open(origin)

    def require_available(self, name: str) -> None:
        check_name(name)
        if name == "mimetype" or name.endswith("/") or name in self._entries:
            raise EPUBError("OUTPUT_CONFLICT", "Staged resource collides with archive member")

    def apply(
        self,
        overlay: dict[str, bytes],
        renames: dict[str, str],
        additions: dict[str, bytes],
        deletions: set[str],
    ) -> None:
        for name, data in overlay.items():
            info = copy(self.getinfo(name))
            info.file_size = len(data)
            self._entries[name] = info
            self._staged_bytes += len(data) - len(self._data.get(name, b""))
            self._data[name] = data
        for name in deletions:
            del self._entries[name]
            self.origins.pop(name, None)
            self._staged_bytes -= len(self._data.pop(name, b""))
        for old, new in renames.items():
            self.require_available(new)
            info = self._entries.pop(old)
            if old not in overlay:
                info = copy(info)
            info.filename = info.orig_filename = new
            self._entries[new] = info
            self.origins[new] = self.origins.pop(old, old)
            if old in self._data:
                self._data[new] = self._data.pop(old)
        for name, data in additions.items():
            self.require_available(name)
            info = ZipInfo(name)
            info.file_size = len(data)
            self._entries[name] = info
            self.origins[name] = None
            self._data[name] = data
            self._staged_bytes += len(data)
        if self._staged_bytes > MAX_STAGED_BYTES:
            raise EPUBError("RESOURCE_LIMIT", "Staged resource bytes exceed transaction limit")
        if len(self._entries) > MAX_ENTRIES:
            raise EPUBError("ARCHIVE_LIMIT", "Staged archive member count exceeds limit")

    def write(self, candidate: Path) -> None:
        from shutil import copyfileobj

        names = set(self._entries)
        names.discard("mimetype")
        total = len(MIMETYPE) + sum(self._entries[name].file_size for name in names)
        names.add("mimetype")
        if len(names) > MAX_ENTRIES or total > MAX_TOTAL_BYTES:
            raise EPUBError("ARCHIVE_LIMIT", "Candidate archive exceeds resource limits")
        check_member_paths(names)
        with candidate_zip(candidate) as output:
            if self.source is not None:
                output.comment = self.source.comment
                renamed = {old: new for new, old in self.origins.items() if old is not None}
                for item in self.source.infolist():
                    name = renamed.get(item.filename, item.filename)
                    if (
                        name == "mimetype"
                        or name not in names
                        or self.origins.get(name, name) != item.filename
                    ):
                        continue
                    info = ZipInfo(name, item.date_time)
                    info.compress_type = item.compress_type
                    info.external_attr = item.external_attr
                    info.comment = item.comment
                    info.create_system = item.create_system
                    if name in self._data:
                        write_member(output, info, self._data[name])
                    else:
                        info.file_size = item.file_size
                        with self.source.open(item) as source, output.open(info, "w") as target:
                            copyfileobj(source, target, length=1024**2)
            for name, origin in self.origins.items():
                if origin is None:
                    write_member(output, name, self._data[name])
