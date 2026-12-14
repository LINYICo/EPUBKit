# Drafts

Use a `.epubkit` workspace for a new book and [transactions](transactions.md) for an existing EPUB. Discover [nested operations](tools.md) before building a request. Reorder by stable chapter IDs. Bind native queries to the same workspace and one resource. For inventories, filter by stored ZIP path before paging.

Clear cover selection before removing its image. Unresolved references may persist during ordinary editing; structural edits and publication check the whole reference graph. Integrity is storage validation, not EPUB conformance.

Query history with `draft.query` and kind=history. Retain a `draft.backup` checkpoint before edits that may need `draft.undo`.

See [transaction recovery hints](transactions.md#recovery-hints) for native edit errors. Bind a new revision only after reviewing the committed state.

Draft metadata `extra` accepts the same explicit accessibility property entries as creation. See [Accessibility](accessibility.md); do not infer compliance from publication validation.

## Storage and publication

An edit batch advances the revision once or rolls back. Budget 256 MiB for the database, 64 MiB for resources, 32 MiB per resource, 1,000 chapters and 3,000 resources.

Structural edits use stable chapter IDs in the expected order. Splitting and merging require a flat reflowable table of contents without a cover. Split destinations belong under `EPUB/text/`.

A prepared publication binds the workspace digest, revision and candidate digest. Prepare again if the workspace changes.

## Checkpoints and recovery

- `draft.backup` and `draft.restore` require a distinct output and verify the resulting snapshot. History lists summaries newest first and cannot reconstruct overwritten bytes.
- `draft.undo` checks the current revision, checkpoint revision and SHA-256. It restores a distinct earlier checkpoint with matching identifier and layout as a new revision, preserving the checkpoint and history.
- On `DRAFT_BUSY`, wait for the other writer to release its lock. On `DRAFT_RECOVERY_REQUIRED`, preserve both files. Use `draft.recover` with authorization and the last committed revision. Never delete the rollback journal. Recovery checks integrity without adding a revision. Requery after a revision mismatch.

See [storage tests](../tests/storage/test_draft.py) for transaction, locking and recovery checks.
