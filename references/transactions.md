# Edit transactions and publication safety

## Existing-book edits

Each operation has its own guard. Business errors inside ordered edits include zero-based operation_index, operation tag, target and submitted preconditions; guard errors provide actual values where available. For dependent operations, prepare a prefix with `staged_queries` (query options without source fields) and use the returned `staged_results` to bind the next edits. These queries see the staged native state before automatic modification timestamps; they do not return a source archive digest. A package query with an empty path selects only the OPF root. Prepare the complete revised plan against the original digest and abort the old preview. Staged queries require an EPUB 3 edit preview; creation and migration are excluded. A fresh preview is required before committing the revised plan. Unmodified members retain their content bytes. No-op EPUB 3 edits return without publishing or validating.

## Publication safety

EPUB 3.3 is the sole write target (OPF 3.0). Use the latest stable official EPUBCheck (see `EPUBCHECK_MIN_VERSION` in `src/epubkit/validation.py`). Validation reports retain the actual checker version. Newer validators may accept later-standard features; successful validation alone does not prove strict EPUB 3.3 conformance. The engine retains its explicit authoring constraints. EPUB 2 input supports inspection and guarded migration. Empty operations migrate legacy input; source-located edits precede migration. Migrate first for EPUB 3-specific operations. Migration maps supported NCX, guide, cover and metadata refinements, normalizes recognized XHTML DTDs and selected legacy date/subject/language/table constructs. Unsupported metadata, invalid URIs or missing required fields stop publication. Migration strictly validates.

`repair_mimetype=true` (default) repairs safely readable noncanonical mimetype packaging. Use `inspect --repairable` and query `repairable=true` to inspect it. Wrong/missing MIME bytes, inconsistent headers, unsafe ZIP paths and prefixed archives are rejected. Repair strictly validates.

Output must be new unless `overwrite_source=true` is explicitly authorized for the exact source digest. Symlink destinations are rejected; advisory locking, identity checks, input and candidate rechecks precede atomic publication. Same-user hostile races and crash durability are not guaranteed. Directory fsync failure reports `validation.durability_issue` after successful publication.

`allow_existing_errors=true` requires explicit approval, eligible EPUB 3 input and unchanged known error resources. Candidate errors must match the same EPUBCheck version and exact diagnostics with multiplicity; fatal, unknown, truncated, changed or new errors fail. Migration/repair cannot use this exception. A published exception has `validated=false` and `validation.baseline_errors_preserved=true`.

Prepare returns candidate, candidate_sha256, plan_sha256, token, manifest_sha256 and expires_at (Unix seconds); no publication or EPUBCheck yet. Approval expires after one hour. Commit verifies input and candidate bytes, validates and atomically publishes the approved candidate. Abort removes a verified preview. A verified commit attempt consumes the preview; incorrect manifest hash does not. Prune requires expiry. No background sweeper.

After interruption, check whether output already exists and matches the approved hash; recover verifies/revalidates known output without writing. Successful publication reports published, validated and output_sha256 separately. cleanup_issue or durability_issue does not mean publication failed; inspect the known output before retrying.

Regular input files only; bounded reads reject changed or oversized files. Request/XML limit is 32 MiB, archive limits are 100,000 entries and 4 GiB expanded size, staged bytes 128 MiB, static full-book scan 128 MiB of XML/CSS and 100,000 URI references. Operation-specific limits also apply.

## Recovery hints

`STALE_SOURCE` reports the expected and actual SHA-256 when a digest comparison fails. Reinspect the source and review the intended edit before constructing a new request. Do not automatically replace the guard. A stale draft revision likewise reports expected and actual revisions.

For supported `STALE_TARGET` errors, `details.recovery` supplies `action=review_and_requery`, `source_kind`, `prefix_count` and source-free query options. The hints identify relevant inspection, not a replacement precondition or a command to run automatically. Review the intended target, guards and all pages. If `prefix_count` is positive, the reported actual values came from a staged prefix that was rolled back. For EPUB, query a separately prepared prefix against the original digest; for Draft, replan against the committed revision or inspect the prefix in an isolated authorized copy. Do not publish a prefix merely to obtain hashes. For Draft native hints, wrap the options in `draft.query` with `kind=native` and bind the draft path in both requests. `STALE_DRAFT` instead points to the summary query. Missing or ambiguous targets may require broader discovery; hints never authorize writes, retries or exceptions.
