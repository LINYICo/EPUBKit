# Drafts

A `.epubkit` workspace stores a new book in SQLite. Use native transactions for existing EPUBs. Draft requests use explicit operation tags.

See [nested discovery](tools.md) for supported operations and enclosing fields. Native edits reuse resource guards; supported structural edits include split/merge and cross-document movement. Unlike ordinary `publication.create`, `draft.chapter_put` requires an explicit chapter filename. Use stable chapter IDs in `draft.reorder.order`; `expected_order` is a precondition only for structural operations whose schema declares it. A native query binds the same source and a single resource. For chapter and resource inventories, an optional `resource` restricts the result to the exact stored ZIP path before pagination. Native responses are always compact and retain explicit empty results, issues and pagination, with the committed revision. `--compact` does not change this format.

Clear cover selection before removing its image. Unresolved references may persist during ordinary editing; structural edits and publication check the whole reference graph. Integrity is storage validation, not EPUB conformance.

Query history with `draft.query` and kind=history. Retain a `draft.backup` checkpoint before edits that may need `draft.undo`.

See [transaction recovery hints](transactions.md#recovery-hints) for native edit errors. Bind a new revision only after reviewing the committed state.

Draft metadata `extra` accepts the same explicit accessibility property entries as creation. See [Accessibility](accessibility.md); do not infer compliance from publication validation.

## Storage and publication

The database uses STRICT tables for book identity and layout, metadata, chapter order, resource bytes and revision summaries. Each edit batch holds a single immediate write transaction. It either advances the revision once or rolls back. The limits are 256 MiB for the database, 64 MiB of resources, 32 MiB per resource, 1,000 chapters and 3,000 resources.

Each structural edit verifies resource digests in both snapshots. Only unchanged reflowable XHTML can reuse import validation during that edit. The final reference scan still checks the entire snapshot.

Structural edits use stable chapter IDs in the expected order. Splitting and merging require a flat reflowable table of contents without a cover. Split destinations belong under `EPUB/text/`. Structural checks and reference queries write a compressed snapshot one verified resource at a time. Snapshots exceeding 4 MiB of compressed data roll over to a temporary file that closes after use.

Publication streams the requested revision directly into the candidate EPUB. The database read transaction closes before EPUBCheck runs. A prepared candidate binds the database digest, revision and candidate digest. Prepare again if the workspace changes.

## Checkpoints and recovery

- `draft.backup` and `draft.restore` require a distinct output and verify the resulting snapshot. History lists summaries newest first and cannot reconstruct overwritten bytes.
- `draft.undo` checks the current revision, checkpoint revision and SHA-256. It restores a distinct earlier checkpoint with matching identifier and layout as a new revision, preserving the checkpoint and history.
- On `DRAFT_BUSY`, wait for the other writer to release its lock. On `DRAFT_RECOVERY_REQUIRED`, preserve both files. Use `draft.recover` with authorization and the last committed revision. Never delete the rollback journal. Recovery checks integrity without adding a revision. Requery after a revision mismatch.

See [storage tests](../tests/storage/test_draft.py) for transaction, locking and recovery checks.
