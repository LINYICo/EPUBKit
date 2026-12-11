# Tool reference

Discover operations with `epubkit tools`; use `--schema --operation OPERATION` for exact contracts, `--category CATEGORY` for a family, or `--schema` for all contracts. Schemas define request fields and static constraints; runtime guards check source-dependent conditions. `query.KIND` (e.g. `query.fonts`) selects an untagged native query schema. For Draft, discover `draft_edit_operations`; use exact native or draft-specific schemas within `draft.edit`. Draft-specific tags expose `draft_edit_request_fields`.

## Guides

| Task | Guide |
| --- | --- |
| Runtime setup and verification | [Environment](environment.md) |
| Text, nodes, metadata, cover | [Content](content.md) |
| Package, spine, navigation, chapters | [Structure](structure.md) |
| Reference counts, assets, images | [Resources](resources.md) |
| CSS rules, dependencies, authored cascade | [Styles](styles.md) |
| Font coverage, license and transformations | [Fonts](fonts.md) |
| Create and export | [Publication](publication.md) |
| Accessibility facts and metadata | [Accessibility](accessibility.md) |
| Existing-book edits, previews, validation, recovery | [Transactions](transactions.md) |
| Revision-bound workspaces | [Drafts](drafts.md) |
| Official sources and API review | [Standards](standards.md) |

## Preferred operations

Prefer exact `style.declaration_replace` with a rules snapshot and `resource.remove` after resource/reference inspection. The older `style.replace`, `resource.remove_unused`, `styles` and `unused` remain supported with distinct guards. Require complete reference checks.

## Queries and errors

Native EPUB queries and edit requests omit a top-level operation tag; other request families use their explicit tag. `query.batch` returns one verified source digest and ordered results; `query_index` identifies a failed query.

Resource paths are decoded ZIP paths. Use `include_digest=true` for source and applicable member hashes. Read all `next_offset` pages for complete orders and inventories. `count_only=true` returns reference totals without rows; require `coverage_complete=true` before relying on a count. `--compact` omits unrelated top-level defaults, retaining explicit empty results, issues, pagination and nested fields. For `nodes`, `metadata` and `package`, set `include_markup=false` to return node identities and digests without serialized subtrees; default output is unchanged.

Errors return `error.code`, `error.message` and optional details/notes, with nonzero exit. Schema failures include bounded issues and a unique operation/query index when available. See [recovery hints](transactions.md#recovery-hints) for interpreting stale-target feedback.

## Digest and position conventions

| Precondition | Value |
| --- | --- |
| `source_sha256` | Entire original file |
| Member `expected_sha256` | Raw uncompressed archive member bytes |
| Node `expected_sha256` | SHA-256 of Unicode subtree serialization without tail |
| `slot_sha256` | Complete current text or tail slot |
| External rule/declaration `expected_sha256` | Serialized rules snapshot returned by `rules` |
| Embedded rule / inline `expected_sha256` | Current XHTML style node / owning node hash |
| `font.embed` `stylesheet_sha256` | Raw stylesheet member digest, not rules snapshot |
| `expected_references` | Count from the complete matching reference query |
| `expected_revision` | Current committed draft revision |

Element paths are one-based element-child positions with root implicit. Node insertion positions and CSS token-list indices are zero-based and include comments; CSS indices also include whitespace. Text offsets are Python Unicode code points. Re-query or bind the actual staged precondition after preceding edits. For consecutive `content.replace_text` operations (including draft edits), `slot_sha256` may be an object such as `{"operation_index": 0}` referencing the zero-based index of an earlier successful text edit in the same uninterrupted text-edit sequence. The referenced operation must have the exact same resource, element path and slot. Other operation types invalidate bindings; current offset and expected text still apply.
