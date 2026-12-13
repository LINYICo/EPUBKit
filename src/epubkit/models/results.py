from typing import Annotated, Literal

from pydantic import ConfigDict, Field

from epubkit.models.base import SHA256, Contract, condition
from epubkit.models.edit import EditRequest, TextLocation
from epubkit.models.publication import CreateRequest, ExportRequest
from epubkit.models.query import QueryOptions, QueryResult


class Change(Contract):
    field: str
    before: str | None
    after: str | None
    resource: str | None = None
    target: TextLocation | None = None
    offset: int | None = None
    path: list[int] | None = None
    reference_count: int | None = None
    rule: int | None = None
    declaration: int | None = None
    before_bytes: int | None = None
    after_bytes: int | None = None
    losses: list[str] = Field(default_factory=list)

    @classmethod
    def at(
        cls,
        field: str,
        resource: str | None,
        before: str | None,
        after: str | None,
        *,
        path: list[int] | None = None,
    ) -> Change:
        return cls(field=field, resource=resource, before=before, after=after, path=path)


class CoverInfo(Contract):
    resource: str
    media_type: str
    sha256: str | None = None


class Inspection(Contract):
    version: str
    package: str
    metadata: dict[str, list[str]]
    sha256: str | None = None
    protected: bool
    cover: CoverInfo | None = None
    cover_issue: str | None = None
    container_issue: str | None = None


class PreviewInfo(Contract):
    token: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    manifest_sha256: SHA256
    candidate_sha256: SHA256
    plan_sha256: SHA256
    expires_at: int
    candidate: str


class EditResult(Contract):
    target_standard: Literal["EPUB 3.3"] = "EPUB 3.3"
    path: str
    changed: bool
    version: str
    changes: list[Change]
    validated: bool
    validation: dict[str, object] | None = None
    preview: PreviewInfo | None = None
    cleanup_issue: str | None = None
    published: bool = False
    output_sha256: SHA256 | None = None
    staged_results: list[QueryResult] | None = None


class PreviewPrepare(Contract):
    model_config = ConfigDict(
        json_schema_extra={
            "if": condition("plan", condition("operation", {"const": "publication.create"})),
            "then": {"properties": {"staged_queries": {"maxItems": 0}}},
        }
    )
    operation: Literal["transaction.prepare"]
    plan: EditRequest | CreateRequest
    staged_queries: Annotated[list[QueryOptions], Field(max_length=20)] = Field(
        default_factory=list
    )


class PreviewAction(Contract):
    operation: Literal["transaction.commit", "transaction.abort", "transaction.prune"]
    output: str
    token: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    manifest_sha256: SHA256


class PreviewRecover(Contract):
    operation: Literal["transaction.recover"]
    output: str
    candidate_sha256: SHA256


PUBLICATION_MODELS = (CreateRequest, ExportRequest)
PREVIEW_MODELS = (PreviewPrepare, PreviewAction, PreviewRecover)


class InputFingerprint(Contract):
    path: str
    sha256: SHA256


class PreviewManifest(Contract):
    token: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]
    plan_sha256: SHA256
    candidate_sha256: SHA256
    expires_at: int
    inputs: list[InputFingerprint]
    result: EditResult
    overwrite_sha256: SHA256 | None = None
    baseline_source: str | None = None
