# Edit transactions and publication safety

## Existing-book edits

Ordered edit errors identify the zero-based operation_index, tag, target and submitted guards; actual values appear when available. For dependent operations, prepare a prefix with `staged_queries` (query options without source fields) and use the returned `staged_results` to bind the next edits. These queries see the staged native state before automatic modification timestamps; they do not return a source archive digest. A package query with an empty path selects only the OPF root. Prepare the complete revised plan against the original digest, abort the old preview and approve only the new candidate. Staged queries require an EPUB 3 edit preview; creation and migration are excluded. Unmodified members retain their content bytes. No-op EPUB 3 edits return without publishing or validating.

## Publication safety

EPUB 3.3 is the sole write target (OPF 3.0). Use the latest stable official EPUBCheck (see [environment](environment.md)). Validation reports retain the actual checker version. Newer validators may accept later-standard features; successful validation alone does not prove strict EPUB 3.3 conformance. EPUB 2 input supports inspection and guarded migration. Empty operations migrate legacy input; source-located edits precede migration. Migrate first for EPUB 3-specific operations. Migration maps supported NCX, guide, cover and metadata refinements, normalizes recognized XHTML DTDs and selected legacy date/subject/language/table constructs. Unsupported metadata, invalid URIs or missing required fields stop publication. Migration strictly validates. Legacy failures may identify the stage, resource, XML line and column or DTD identifiers. A recognized XHTML DTD with its exact HTTPS W3C system identifier can be normalized without loading the DTD; unknown DTDs, internal entities and malformed XML remain rejected.

`repair_mimetype=true` (default) repairs safely readable noncanonical mimetype packaging. Use `inspect --repairable` and query `repairable=true` to inspect it. Wrong/missing MIME bytes, inconsistent headers, unsafe ZIP paths and prefixed archives are rejected. Repair strictly validates.

Output must be new unless `overwrite_source=true` is explicitly authorized for the exact source digest. Symlink destinations are rejected; advisory locking, identity checks, input and candidate rechecks precede atomic publication. Same-user hostile races and crash durability are not guaranteed. Directory fsync failure reports `validation.durability_issue` after successful publication.

`allow_existing_errors=true` requires explicit approval, eligible EPUB 3 input and unchanged known error resources. Candidate errors must match the same EPUBCheck version and exact diagnostics with multiplicity; fatal, unknown, truncated, changed or new errors fail. Migration/repair cannot use this exception. A published exception has `validated=false` and `validation.baseline_errors_preserved=true`.

Prepare returns candidate, candidate_sha256, plan_sha256, token, manifest_sha256 and expires_at (Unix seconds); no publication or EPUBCheck yet. Approval expires after one hour. Commit verifies input and candidate bytes, validates and atomically publishes the approved candidate. Abort removes a verified preview. A verified commit attempt consumes the preview; incorrect manifest hash does not. Prune requires expiry. No background sweeper.

After interruption, check whether output already exists and matches the approved hash; recover verifies/revalidates known output without writing. Successful publication reports published, validated and output_sha256 separately. cleanup_issue or durability_issue does not mean publication failed; inspect the known output before retrying.

Regular input files only; bounded reads reject changed or oversized files. Request/XML 32 MiB; archive 100,000 entries and 4 GiB expanded; staged 128 MiB; reference scan 128 MiB and 100,000 references. Operation-specific limits also apply.

## Recovery hints

For a failed chapter merge, distinguish the retained chapter’s `expected_sha256` from the following chapter’s `following_sha256`. Review both chapters in the same staged state, including reading order, the nested TOC and links to the following chapter.

When removal reports `coverage_complete=false`, `total` counts only observed references. Resolve the reported issues before considering deletion, even if the manifest is the only known reference.

`STALE_SOURCE`, `STALE_IMAGE` and `STALE_FONT` report the expected and actual SHA-256 when a source or external input digest comparison fails. An indexed edit failure retains its target guards under `target_expected` when `expected` holds the input digest. An interrupted or incomplete read cannot report a verified actual digest. Reinspect the source and review the intended edit before constructing a new request. Do not automatically replace the guard. A stale draft revision likewise reports expected and actual revisions.

For supported `STALE_TARGET` errors, `details.recovery` supplies `action=review_and_requery`, `source_kind`, `prefix_count` and source-free query options. The hints identify relevant inspection, not a replacement precondition or a command to run automatically. Review the intended target, guards and all pages. If `prefix_count` is positive, the reported actual values came from a staged prefix that was rolled back. For EPUB, query a separately prepared prefix against the original digest; for Draft, replan against the committed revision or inspect the prefix in an isolated authorized copy. Do not publish a prefix merely to obtain hashes. For Draft native hints, wrap the options in `draft.query` with `kind=native` and bind the draft path in both requests. `STALE_DRAFT` instead points to the summary query. Draft chapter and asset failures provide a source-free top-level `query` for `chapters` or `resources`, with actual resource digests or order when known. Bind the draft source and read all pages. Missing or ambiguous targets may require broader discovery; hints never authorize writes, retries or exceptions.
