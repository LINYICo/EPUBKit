from pathlib import Path
from typing import get_args
from zipfile import ZipFile

from epubkit.book.archive import check_archive, digest
from epubkit.models import EditRequest, Inspection, MetadataField, Operation


def inspect_book(source: Path, include_digest: bool = False, cover_digest: bool = False) -> Inspection:
    from epubkit.book.package import Package

    with source.open("rb") as stream:
        sha256 = digest(stream) if include_digest else None
        with ZipFile(stream) as archive:
            check_archive(archive)
            return Package(archive).inspect(sha256, cover_digest)


def tool_specs(schema: bool) -> dict[str, object]:
    result: dict[str, object] = {
        "operations": [get_args(model.model_fields["operation"].annotation)[0] for model in get_args(Operation)],
        "implemented_fields": list(get_args(MetadataField)),
    }
    if schema:
        result["request_schema"] = EditRequest.model_json_schema()
    return result
