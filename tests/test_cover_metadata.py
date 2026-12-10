import hashlib
import json
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import pytest
from PIL import Image
from pydantic import ValidationError
from typer.testing import CliRunner

from epubkit.book.archive import path_digest
from epubkit.book.paths import resolve_resource
from epubkit.cli import app
from epubkit.engine import inspect_book
from epubkit.models import (
    CoverReplace,
    EditRequest,
    EPUBError,
    MetadataAdd,
    MetadataRemove,
    MetadataReplace,
)
from epubkit.transaction import execute


def make_image(path: Path, color: str, image_format: str = "PNG") -> bytes:
    with Image.new("RGB", (40, 60), color) as image:
        image.save(path, format=image_format)
    return path.read_bytes()


@pytest.fixture
def publication(tmp_path: Path) -> Path:
    path = tmp_path / "book.epub"
    old_cover = make_image(tmp_path / "old.png", "red")
    container = (
        b'<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        b'<rootfiles><rootfile full-path="OPS/book.opf"/></rootfiles></container>'
    )
    package = (
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'version="3.0"><metadata><dc:title>Old</dc:title>'
        '<dc:language>en</dc:language><dc:creator id="author">Author</dc:creator>'
        "<dc:subject>Old subject</dc:subject>"
        '<meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>'
        '</metadata><manifest><item id="cover" '
        'href="Images/cover%20art.png" media-type="image/png" properties="cover-image"/>'
        "</manifest><spine/></package>"
    )
    with ZipFile(path, "w") as archive:
        archive.writestr("mimetype", b"application/epub+zip", compress_type=ZIP_STORED)
        archive.writestr("META-INF/container.xml", container)
        archive.writestr("OPS/book.opf", package)
        archive.writestr("OPS/Images/cover art.png", old_cover)
        archive.writestr("OPS/text.xhtml", b'<img src="Images/cover%20art.png"/>')
    return path


def cover_operation(publication: Path, image: Path) -> CoverReplace:
    cover = inspect_book(publication, cover_digest=True).cover
    assert cover is not None and cover.sha256 is not None
    return CoverReplace(
        operation="cover.replace",
        resource=cover.resource,
        expected_sha256=cover.sha256,
        image=str(image),
        image_sha256=path_digest(image),
    )


def test_mixed_transaction(
    publication: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = path_digest(publication)
    replacement = tmp_path / "replacement.png"
    data = make_image(replacement, "blue")
    output = tmp_path / "edited.epub"
    calls = []

    def validate(path: Path) -> tuple[bool, dict[str, object]]:
        calls.append(path)
        return True, {"messages": []}

    monkeypatch.setattr("epubkit.publication.atomic.validate", validate)
    result = execute(
        EditRequest(
            source=str(publication),
            output=str(output),
            source_sha256=original,
            operations=[
                MetadataAdd(
                    operation="metadata.add",
                    field="publisher",
                    expected_count=0,
                    value="Publisher",
                ),
                MetadataRemove(
                    operation="metadata.remove", field="subject", expected="Old subject"
                ),
                MetadataReplace(field="title", expected="Old", value="New"),
                cover_operation(publication, replacement),
            ],
        )
    )
    assert result.validated and len(calls) == 1
    assert path_digest(publication) == original
    inspection = inspect_book(output, cover_digest=True)
    assert inspection.metadata["publisher"] == ["Publisher"]
    assert inspection.metadata["title"] == ["New"]
    assert "subject" not in inspection.metadata
    assert inspection.cover is not None
    assert inspection.cover.sha256 == hashlib.sha256(data).hexdigest()
    with ZipFile(publication) as old, ZipFile(output) as new:
        assert old.namelist() == new.namelist()
        assert old.read("OPS/text.xhtml") == new.read("OPS/text.xhtml")
        assert new.read("OPS/Images/cover art.png") == data


def test_reject_wrong_media_type(publication: Path, tmp_path: Path) -> None:
    image = tmp_path / "replacement.jpg"
    make_image(image, "blue", "JPEG")
    output = tmp_path / "edited.epub"
    with pytest.raises(EPUBError, match="preserve cover media type"):
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=path_digest(publication),
                operations=[cover_operation(publication, image)],
            )
        )
    assert not output.exists()


def test_reject_stale_cover(publication: Path, tmp_path: Path) -> None:
    image = tmp_path / "replacement.png"
    make_image(image, "blue")
    output = tmp_path / "edited.epub"
    operation = cover_operation(publication, image).model_copy(
        update={"expected_sha256": "0" * 64}
    )
    with pytest.raises(EPUBError, match="Cover digest"):
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=path_digest(publication),
                operations=[operation],
            )
        )
    assert not output.exists()


def test_reject_referenced_metadata(publication: Path, tmp_path: Path) -> None:
    output = tmp_path / "edited.epub"
    original = path_digest(publication)
    with pytest.raises(EPUBError, match="reference analysis"):
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=original,
                operations=[
                    MetadataReplace(field="title", expected="Old", value="New"),
                    MetadataRemove(
                        operation="metadata.remove", field="creator", expected="Author"
                    ),
                ],
            )
        )
    assert path_digest(publication) == original
    assert not output.exists()


def test_reject_last_title(publication: Path, tmp_path: Path) -> None:
    output = tmp_path / "edited.epub"
    with pytest.raises(EPUBError, match="last required"):
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=path_digest(publication),
                operations=[
                    MetadataRemove(
                        operation="metadata.remove", field="title", expected="Old"
                    )
                ],
            )
        )
    assert not output.exists()


@pytest.mark.parametrize(
    ("href", "code"),
    [
        ("../../outside.png", "UNSAFE_PATH"),
        ("%2fetc", "UNSUPPORTED_URI"),
        ("http://example.com/a", "UNSUPPORTED_URI"),
        ("a%ZZ", "UNSUPPORTED_URI"),
        ("a#b", "UNSUPPORTED_URI"),
        (" a.png", "UNSUPPORTED_URI"),
        ("a b.png", "UNSUPPORTED_URI"),
        ("Images/", "UNSUPPORTED_URI"),
    ],
)
def test_invalid_resource_uri(href: str, code: str) -> None:
    with pytest.raises(EPUBError) as error:
        resolve_resource("OPS/book.opf", href)
    assert error.value.code == code


def test_relative_resource() -> None:
    assert (
        resolve_resource("OPS/package.opf", "Images/cover.png")
        == "OPS/Images/cover.png"
    )


def test_cli_tools_contract() -> None:
    result = CliRunner().invoke(app, ["tools", "--schema"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert set(payload["operations"]) == {
        "metadata.replace",
        "metadata.add",
        "metadata.remove",
        "metadata.node_add",
        "metadata.node_replace",
        "metadata.node_remove",
        "metadata.identifier_replace",
        "cover.replace",
        "cover.set",
        "content.replace_text",
        "content.replace_range",
        "spine.reorder",
        "navigation.rename",
        "resource.rename",
        "content.anchor_rename",
        "style.replace",
        "font.subset",
        "font.convert",
        "image.transform",
        "font.deobfuscate",
        "font.replace",
        "font.embed",
        "chapter.add",
        "chapter.remove",
        "chapter.split",
        "chapter.merge",
        "resource.remove_unused",
        "content.node_add",
        "content.node_replace",
        "content.node_remove",
        "content.node_move",
        "content.node_move_between",
        "content.node_copy",
        "content.attribute",
        "style.rule_add",
        "style.rule_replace",
        "style.rule_remove",
        "style.declaration_add",
        "style.declaration_remove",
        "style.declaration_replace",
        "style.inline_add",
        "style.inline_replace",
        "style.inline_remove",
        "style.copy_between",
        "resource.add",
        "resource.replace",
        "resource.remove",
        "package.attribute",
        "spine.item_add",
        "spine.item_remove",
        "navigation.node_add",
        "navigation.node_remove",
        "navigation.node_move",
        "navigation.target_replace",
        "content.node_copy_between",
    }
    assert "request_schema" in payload


def test_reject_unknown_operation() -> None:
    with pytest.raises(ValidationError):
        EditRequest.model_validate_json(
            json.dumps(
                {
                    "source": "a.epub",
                    "output": "b.epub",
                    "source_sha256": "0" * 64,
                    "operations": [
                        {
                            "operation": "metadata.unknown",
                            "field": "title",
                            "expected": "Old",
                            "value": "New",
                        }
                    ],
                }
            )
        )


@pytest.mark.parametrize("field", ["title", "language"])
@pytest.mark.parametrize("add", [False, True])
def test_required_metadata_cannot_be_blank(
    publication: Path, tmp_path: Path, field: str, add: bool
) -> None:
    original = path_digest(publication)
    output = tmp_path / "blank.epub"
    operation = (
        MetadataAdd.model_validate(
            {
                "operation": "metadata.add",
                "field": field,
                "expected_count": 1,
                "value": " ",
            }
        )
        if add
        else MetadataReplace.model_validate(
            {
                "field": field,
                "expected": "Old" if field == "title" else "en",
                "value": " ",
            }
        )
    )
    with pytest.raises(EPUBError) as error:
        execute(
            EditRequest(
                source=str(publication),
                output=str(output),
                source_sha256=original,
                operations=[operation],
            )
        )
    assert error.value.code == "INVALID_METADATA"
    assert not output.exists() and path_digest(publication) == original
