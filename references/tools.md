# Tool reference

Run `epubkit tools` to discover categories and operations. Use `epubkit tools --schema --operation OPERATION` for an exact contract, including `query.KIND` for a native query (for example `query.fonts`), `--category CATEGORY` for a family, or `--schema` alone for all contracts. The schemas are the authority for operation names, fields, types, defaults and static constraints. Native queries retain their existing untagged request format; `query.KIND` is a discovery selector, not a request operation. Runtime validation also checks source-dependent conditions. `draft_edit_operations` lists the nested draft edit subset. For draft-specific nested tags, exact discovery returns `draft_edit_request_fields`; for shared native tags, use their native operation schema inside the `draft.edit` envelope. Read the relevant guide for semantics. Conditional edit schemas require non-null fields for the selected tag and restrict unused fields to null (or omission); the executor checks the same policies before editing.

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

For new plans prefer `style.declaration_replace` with the current rules snapshot over the older `style.replace` value interface. Prefer `resource.remove` for explicit asset removal after inspecting resources and references. Keep `style.replace`, `resource.remove_unused`, `styles` and `unused` available for existing requests; their distinct guards and result semantics still apply. Do not substitute the agent's judgment for complete reference checks.

## Queries and errors

EPUB queries and edit requests omit a top-level operation tag; tagged request families use their explicit tag. Use `epubkit tools --schema --category query` for query contracts. `query.batch` shares one verified archive and returns its source digest and ordered results. Same-target reference pages share a scan. Required fields and query options are checked before executing any batch query. `query_index` identifies a failed query.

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

Element paths are one-based element-child positions with root implicit. Node insertion positions and CSS token-list indices are zero-based and include comments; CSS indices also include whitespace. Text offsets are Python Unicode code points. Re-query or bind the actual staged precondition after preceding edits. For consecutive `content.replace_text` operations (including draft edits), `slot_sha256` may be an object such as `{"operation_index": 0}` referencing the zero-based index of an earlier successful text edit in the same uninterrupted text-edit sequence. The referenced operation must have the exact same resource, element path and slot. The engine binds its resulting digest and still checks the explicit current offset and expected text. Other operation types invalidate these bindings. Literal digests retain their original behavior.
