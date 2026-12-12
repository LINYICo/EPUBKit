# SQLite workspace

A `.epubkit` file is a persistent workspace for a new book. Existing EPUBs are edited directly as ZIP/XML/CSS.

## Storage model

The workspace uses Python's standard-library `sqlite3`. The schema version is 1 and the application ID is `0x45504B54`. Storage uses STRICT tables, foreign keys, DELETE journaling, short transactions and full synchronization for writes. Writes begin with `BEGIN IMMEDIATE`; unsupported schemas and inconsistent data are rejected.

| Table | Stored data |
| --- | --- |
| `book` | Identifier, layout, revision and cover |
| `metadata` | Title, language, creators and additional DC fields |
| `chapters` | Stable ID, resource, order, title, NAV depth and viewport |
| `resources` | Path, media type, native bytes and SHA-256 |
| `revisions` | Revision and operation summary |

XHTML is the sole chapter content representation. CSS and assets retain native bytes. A successful edit batch advances one revision atomically. The revision log records summaries; complete earlier content requires explicit backup checkpoints.

| Limit | Value |
| --- | ---: |
| Database | 256 MiB |
| Stored resources | 64 MiB |
| Single resource | 32 MiB |
| Chapters | 1,000 |
| Resources | 3,000 |

Publication and query-specific limits also apply. The implementation is authoritative for the schema and limits.

## Workspace lifecycle

| Operation | Purpose |
| --- | --- |
| `draft.create` | Create an empty workspace with metadata and layout |
| `draft.query` | Read summary, chapters, resources, text, native queries, references, fonts, integrity or history |
| `draft.edit` | Apply ordered edits with the current `expected_revision` |
| `draft.publish` | Publish a selected revision or prepare it for review |
| `draft.backup` / `draft.restore` | Copy a consistent revision to a distinct workspace |
| `draft.undo` | Restore an explicit earlier checkpoint as a new revision |
| `draft.recover` | Recover an interrupted rollback journal with authorization |

Discover the live `draft_request_schema` and `draft_query_schema` with `epubkit tools --schema`. Query the current revision before each write. See [Draft operations](../references/drafts.md) for request semantics.

## Editing and queries

Draft edits include chapter put/remove/reorder, metadata set, image/CSS/licensed font put, guarded asset removal and cover set. Native text, node, attribute and CSS operations share document dispatch and check current resource preconditions. Consecutive text replacements reuse the parsed resource and can bind a previous same-slot digest by operation index; other operation types invalidate this binding. Each operation persists its native bytes and checks the resulting digest and workspace limits within the same transaction.

Reference queries return explicit rows, issues, pagination and coverage, including empty results. A nested native query supports `content`, `nodes`, `style_inventory` (external CSS) and `rules` for a single resource and must identify the same draft source. A native content query requires search text.

Structural split, merge and cross-document node moves/copies reuse native migration logic with complete reference checks. Split and merge require a flat reflowable TOC without a cover; expected order contains stable draft chapter IDs. Split destinations must be under `EPUB/text/`; merge cannot retain fragment-level TOC entries. Ordinary edits may temporarily leave unresolved references.

## Publication

Reference queries use bounded in-memory publication resources. Structural operations reuse snapshots, with a disk fallback at the staged-memory limit, and check rebuilt references before committing.

Publication reads a consistent revision, materializes the inputs for the shared EPUB builder, checks references and validates using the latest stable official EPUBCheck (minimum 5.4.0) before atomic output. `prepare=true` binds approval to the database digest, revision and candidate digest. A draft change requires a new preview. Publication does not modify the workspace.

## History, checkpoints and recovery

### History and undo

The history query returns revision summaries newest first with offset/limit pagination. Before an edit that might need undo, create a checkpoint with `draft.backup` and retain its revision and file digest.

`draft.undo` requires the current source, expected revision, checkpoint path, checkpoint revision and checkpoint SHA-256. It verifies a distinct earlier checkpoint of the same identifier and layout, restores metadata, resources, chapter order and cover atomically, and appends a new revision without discarding the current history. The checkpoint remains unchanged.

### Backup and restore

Both operations use the SQLite Backup API, verify schema, resource digests and revision sequence, and require distinct output. The integrity query checks storage consistency; EPUB conformance is established separately at publication.

### Interrupted writes

| Condition | Required handling |
| --- | --- |
| `DRAFT_RECOVERY_REQUIRED` | Preserve the database and journal. With authorization, use `draft.recover` and the last known committed revision. |
| `DRAFT_BUSY` | Another process holds a lock; preserve the files and retry only after the lock is released. |
| Revision mismatch | Re-query the committed state before submitting edits. Physical rollback may already have occurred. |

SQLite performs rollback under its own locks. Recovery checks integrity without creating an editorial revision. Never remove the rollback journal or bypass locking.

## Verification

[Draft regression tests](../tests/test_draft.py) cover rollback, revision conflicts, backup/restore, interrupted recovery and EPUBCheck publication. Independent large-transaction recovery retesting remains a delivery acceptance requirement.

## References

Previously verified 2026-12-09/10: [Python sqlite3](https://docs.python.org/3.15/library/sqlite3.html), [STRICT tables](https://www.sqlite.org/stricttables.html), [PRAGMA](https://www.sqlite.org/pragma.html), [foreign keys](https://www.sqlite.org/foreignkeys.html), [Backup API](https://www.sqlite.org/backup.html), [locking and hot journals](https://www.sqlite.org/lockingv3.html).
