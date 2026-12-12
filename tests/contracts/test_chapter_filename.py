import pytest
from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator
from pydantic import ValidationError

from epubkit.draft.contracts import DraftChapterPut, DraftEdit
from epubkit.engine import tool_specs
from epubkit.models import CreateChapter


@pytest.fixture(scope="module")
def validators() -> tuple[Validator, Validator]:
    schemas = tool_specs(True, operation="draft.chapter_put")["operation_schemas"]
    assert isinstance(schemas, dict)
    direct = schemas["DraftChapterPut"]
    nested = DraftEdit.model_json_schema()
    for schema in (direct, nested):
        Draft202012Validator.check_schema(schema)
    return Draft202012Validator(direct), Draft202012Validator(nested)


@pytest.mark.parametrize(
    ("include", "filename", "valid"),
    [
        (False, None, False),
        (True, None, False),
        (True, "", False),
        (True, "chapter.html", False),
        (True, "../chapter.xhtml", False),
        (True, "a" * 123 + ".xhtml", False),
        (True, "a" * 122 + ".xhtml", True),
        (True, "chapter.xhtml", True),
        (True, 1, False),
    ],
)
def test_draft_filename_instance_schema(
    validators: tuple[Validator, Validator],
    include: bool,
    filename: str | int | None,
    valid: bool,
) -> None:
    chapter: dict[str, object] = {
        "title": "Chapter",
        "source": "chapter.txt",
        "sha256": "0" * 64,
        "format": "txt",
    }
    if include:
        chapter["filename"] = filename
    operation = {
        "operation": "draft.chapter_put",
        "id": "chapter",
        "chapter": chapter,
    }
    request = {
        "operation": "draft.edit",
        "source": "book.epubkit",
        "expected_revision": 0,
        "operations": [operation],
    }
    for validator, payload, model in (
        (validators[0], operation, DraftChapterPut),
        (validators[1], request, DraftEdit),
    ):
        assert validator.is_valid(payload) == valid
        if valid:
            model.model_validate(payload)
        else:
            with pytest.raises(ValidationError):
                model.model_validate(payload)


@pytest.mark.parametrize("include", [False, True])
def test_direct_creation_filename_remains_optional(include: bool) -> None:
    chapter: dict[str, object] = {
        "title": "Chapter",
        "source": "chapter.txt",
        "sha256": "0" * 64,
        "format": "txt",
    }
    if include:
        chapter["filename"] = None
    schema = CreateChapter.model_json_schema()
    Draft202012Validator.check_schema(schema)
    assert Draft202012Validator(schema).is_valid(chapter)
    assert CreateChapter.model_validate(chapter).filename is None
