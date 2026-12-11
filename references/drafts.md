# Drafts

See [SQLite workspace](../docs/SQLite.md) for storage, revision, recovery and structural constraints. Draft requests use explicit operation tags.

See [nested discovery](tools.md) for supported operations and enclosing fields. Native edits reuse resource guards; supported structural edits include split/merge and cross-document movement. Unlike ordinary `publication.create`, `draft.chapter_put` requires an explicit chapter filename. Use stable chapter IDs in `draft.reorder.order`; `expected_order` is a precondition only for structural operations whose schema declares it. A native query binds the same source and a single resource. For chapter and resource inventories, an optional `resource` restricts the result to the exact stored ZIP path before pagination. Native responses are always compact and retain explicit empty results, issues and pagination, with the committed revision. `--compact` does not change this format.

Clear cover selection before removing its image. Unresolved references may persist during ordinary editing; structural edits and publication check the whole reference graph. Integrity is storage validation, not EPUB conformance.

Query history with `draft.query` and kind=history. Retain a `draft.backup` checkpoint before edits that may need `draft.undo`; see the [SQLite guide](../docs/SQLite.md) for revision and digest binding.

See [transaction recovery hints](transactions.md#recovery-hints) for native edit errors. Bind a new revision only after reviewing the committed state.

Draft metadata `extra` accepts the same explicit accessibility property entries as creation. See [Accessibility](accessibility.md); do not infer compliance from publication validation.
