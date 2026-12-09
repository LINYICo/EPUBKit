from typing import get_args

from epubkit import draft, models
from epubkit.draft import contracts, native, service, snapshot, store
from epubkit.models import base, edit, publication, query, results


def test_contract_exports() -> None:
    assert models.Contract is base.Contract
    assert models.EPUBError is base.EPUBError
    assert models.EditRequest is edit.EditRequest
    assert models.QueryRequest is query.QueryRequest
    assert models.CreateRequest is publication.CreateRequest
    assert models.PreviewPrepare is results.PreviewPrepare
    assert all(
        issubclass(operation, base.Contract) for operation in get_args(edit.Operation)
    )
    assert draft.DraftEdit is contracts.DraftEdit
    assert draft.DraftQuery is contracts.DraftQuery


def test_draft_exports() -> None:
    assert draft.create_draft is store.create_draft
    assert draft.edit_draft is service.edit_draft
    assert draft.query_native is native.query_native
    assert draft.publish_draft is snapshot.publish_draft
    assert draft.query_draft is service.query_draft
    assert draft.recover_draft is store.recover_draft
    assert draft.SCHEMA_VERSION == 1
