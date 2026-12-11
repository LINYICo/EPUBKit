# SQLite workspace

A `.epubkit` file is a persistent workspace for a new book. Existing EPUBs are edited directly as ZIP/XML/CSS, without a database.

## Storage

Standard-library `sqlite3`; schema version 1, application ID `0x45504B54`, STRICT tables, foreign keys, DELETE journal and short transactions. Writes use `BEGIN IMMEDIATE` and full synchronization. Unknown schema or inconsistent data is rejected.

| Table | Data |
| --- | --- |
| book | Identifier, layout, revision, cover |
| metadata | Title, language, creators, additional DC fields |
| chapters | Stable ID, resource, order, title, NAV depth, viewport |
| resources | Path, media type, native bytes, SHA-256 |
| revisions | Revision and operation summary |

XHTML is the only content representation; CSS and assets retain native bytes. Each successful edit batch advances one revision and persists atomically. Revision summaries record operations; full historical content is retained in explicit backup checkpoints, not automatically in the workspace. Consecutive text edits may bind a previous same-slot digest by operation index within a draft edit; other operations invalidate the binding.

| Limit | Value |
| --- | ---: |
| Database | 256 MiB |
| Stored resources | 64 MiB |
| Single resource | 32 MiB |
| Chapters | 1,000 |
| Resources | 3,000 |

Publication and query-specific limits also apply.

## Workflow

| Operation | Purpose |
| --- | --- |
| `draft.create` | Create an empty workspace with metadata and layout |
| `draft.query` | Summary, chapters, resources, text, native queries, references, fonts, integrity or history |
| `draft.edit` | Apply explicit edits bound to `expected_revision` |
| `draft.publish` | Publish the selected revision; optionally prepare for approval |
| `draft.backup` / `draft.restore` | Copy a consistent revision into a new workspace |
| `draft.undo` | Restore an explicit earlier checkpoint as a new revision |
| `draft.recover` | Explicitly recover an interrupted rollback journal |

Discover `draft_request_schema` and `draft_query_schema` with `epubkit tools --schema`. Query the current revision before every write.

Draft edits include chapter put/remove/reorder, metadata set, image/CSS/licensed font put, guarded asset removal and cover set. Native text, node, attribute and CSS operations use current resource preconditions and shared document-operation dispatch. Consecutive text replacements on the same resource reuse the parsed document. Each operation still persists its bytes and checks the updated resource digest and workspace limits inside the same transaction.

Reference queries return explicit rows, issues, pagination and coverage, including empty results. A nested native query supports content, nodes, styles and rules for a single resource and must name the same draft source. A native content query requires search text.

Structural split, merge and cross-document node moves/copies use the native migration logic and complete reference checks. Split/merge require a flat reflowable TOC without a cover; expected order contains stable draft IDs. Split destination must be under `EPUB/text/`; merge cannot retain fragment-level TOC entries. Ordinary draft edits may temporarily leave unresolved references.

## Publication

Reference queries construct bounded in-memory publication resources. Structural edits reuse the same snapshot machinery with disk fallback at the staged-memory limit, then validate the rebuilt references before commit.

Publication reads a consistent revision, materializes inputs for the shared builder, checks references and uses the latest stable EPUBCheck (minimum 5.4.0) with atomic output. `prepare=true` binds approval to the database digest, revision and candidate digest. Draft changes require a fresh preview. Publication does not modify the draft.

## History, backup and recovery

Backup and restore use the SQLite Backup API, verify schema, resource digests and revision sequence, and require a distinct output. Use `draft.query` kind `integrity` to inspect storage; this does not establish EPUB conformance.

`draft.query` with `kind=history` returns newest-first revision and operation summaries, with offset/limit pagination. Before changes that may need undo, create a checkpoint using `draft.backup` and retain its revision and file digest. `draft.undo` takes source, expected_revision, checkpoint, checkpoint_revision and checkpoint_sha256. It requires a distinct earlier checkpoint of the same identifier and layout, verifies its integrity and digest, restores metadata, resources, chapter order and cover atomically, and appends a new revision without discarding the current log. It does not modify the checkpoint. There is no automatic snapshot for every revision.

After `DRAFT_RECOVERY_REQUIRED`, preserve the database and journal. With authorization, execute `draft.recover` using the last known committed revision. SQLite performs rollback under its own locks; recovery checks integrity without creating an editorial revision. `DRAFT_BUSY` means another process holds a lock. Never delete the journal or bypass locking. A revision mismatch stops business changes, though physical rollback may already have occurred.

CI covers rollback, revision conflicts, backup/restore, interrupted recovery and EPUBCheck publication. Independent large-transaction recovery retesting remains a delivery acceptance requirement.

## References

Previously verified 2026-12-09/10: [Python sqlite3](https://docs.python.org/3.15/library/sqlite3.html), [STRICT tables](https://www.sqlite.org/stricttables.html), [PRAGMA](https://www.sqlite.org/pragma.html), [foreign keys](https://www.sqlite.org/foreignkeys.html), [Backup API](https://www.sqlite.org/backup.html), [locking and hot journals](https://www.sqlite.org/lockingv3.html).
