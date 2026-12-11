# Drafts

See [SQLite workspace](../docs/SQLite.md) for storage, revision, recovery and structural constraints. Draft requests use explicit operation tags.

Discover nested operations in `draft_edit_operations`; use `epubkit tools --schema --operation draft.chapter_put` for a draft-specific edit contract and its enclosing request fields. Native text/range/node/attribute and CSS rule/declaration/inline edits reuse current resource guards; supported structural operations include split/merge and cross-document movement. Check the schema for the exact draft subset. `draft.chapter_put` requires an explicit non-null `chapter.filename`; ordinary `publication.create` can still generate chapter filenames automatically. Use stable chapter IDs in `draft.reorder.order`; `expected_order` is a precondition only for structural operations whose schema declares it. A native query binds the same source and a single resource. For chapter and resource inventories, an optional `resource` restricts the result to the exact stored ZIP path before pagination. Native responses are always compact and retain explicit empty results, issues and pagination, with the committed revision. `--compact` does not change this format.

Draft metadata extra uses additional Dublin Core values; licensed font assets retain native bytes. Clear cover selection before removing its image. Unresolved references may persist during ordinary editing; structural edits and publication check the whole reference graph. Integrity is storage validation, not EPUB conformance.

Draft history uses `draft.query` with kind=history. For undo, retain an earlier `draft.backup` checkpoint and submit `draft.undo` with source, expected_revision, checkpoint, checkpoint_revision and checkpoint_sha256. Restoring creates a new revision, preserving prior summaries. See the [SQLite guide](../docs/SQLite.md).

See [transaction recovery hints](transactions.md#recovery-hints) for native edit errors. Bind a new revision only after reviewing the committed state.

Draft metadata `extra` accepts the same explicit accessibility property entries as creation. See [Accessibility](accessibility.md); do not infer compliance from publication validation.
