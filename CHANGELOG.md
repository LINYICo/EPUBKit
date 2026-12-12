# Changelog

## Unreleased

All entries describe development toward 0.1.0; no release date is implied.

### Breaking changes

- Replace `styles` and `style.replace` with `style_inventory` and `style.declaration_replace` in EPUB and Draft requests. Regenerate previews that contain staged query results before committing. The inventory includes nested rules. Filter by resource and rule path, and use the latest digest for each edit.
- Use `resource.remove` with a resource path and digest instead of `resource.remove_unused`. The `unused` query still lists conservative raster candidates. Removal independently checks the manifest, cover and references.

- Retire `style_dependencies` and its result field. Inspect rule conditions via `style_inventory` and query `selector` per document. Automatic cross-document match summaries are no longer available.
- Retire `style_cascade`, `font_usage` and `font_references`. Use `style_inventory`, `selector`, `fonts` and `references` to inspect authored declarations, coverage and links. Requests no longer accept `media_context` or `style_property`.
- Remove `font.subset`, `font.convert`, their CSS migration options and the `subset_supported` result field. Prepare font files externally before embedding or replacing them. Existing EPUB resources are preserved.

### EPUB and Draft refactor

- Unify native document dispatch, query constraints, stylesheet validation and resource guards; expose exact native query schemas.
- Preserve compact font and Draft reference results, align CSS reference-sensitive checks and extend digest/legacy diagnostics.
- Release parsed resources at existing transaction flush boundaries; register native edit profiling and specialized-query ablation.
- Verified the refactor with macOS and Linux CI, public EPUB fixtures, paired Memray profiles and isolated Agent trials. See [benchmark evidence](benchmarks/README.md), [Agent trials](benchmarks/agent-ablation.md) and [feature trials](benchmarks/feature-ablation.md).

### Fixed

- Require an explicit chapter filename in Draft input validation and discovery schemas while retaining automatic filenames for direct EPUB creation.

- Apply exact Draft resource filters before pagination and retain indexed lookup; report oversized element paths as stale targets. Remove the remaining permissive reference scan mode and reuse the standard file digest API for staged in-memory members.

- Verify validator exit status independently of diagnostic severity, reject malformed report shapes, and check generated element paths and final text against independent expected values. Extend documentation link checks.

- Align reference query coverage with structural edit guards; preserve valid external OPF metadata links and reject malformed HTTP destinations. Return actual draft digests and recovery queries for stale chapter and resource operations.

- Authenticate Linux EPUBCheck release metadata requests and retry release downloads while retaining SHA-256 verification.

- Unify external input digest comparisons with source guards, retaining input and target diagnostics and operation-specific error codes (RET-Q-I01).

- Accept full Git SHA-1 and SHA-256 commit IDs in ablation plans, validate generated plans, reject dirty scoring checkouts and duplicate verified transcript evidence (AGT-01).

- Preserve explicit empty and paginated draft native query results (CON-I02); unify source digest mismatch diagnostics (CON-I01) and clarify draft order semantics (CON-I03).
- Detect an unambiguous stable EPUBCheck version amid JVM startup diagnostics (ENV-01).

### Added

- Accept explicit W3C accessibility discovery metadata in creation and draft publication; expose optional markup-free node queries and additional stale-target recovery hints.

- Dedicated paired CLI/API regression profiling against the pre-contract-refactor baseline, with phase timings and focused Memray allocation evidence.

- Tag-specific field policies for shared edit models, reflected in exact and family schemas and checked by EPUB and draft transactions (CON-I05).

- Verify registered ablation guidance hashes, raw transcript evidence, model identity and validator version; preserve XML comments and CSS token boundaries during grading.

- Exact single-tag schema discovery for shared operation contracts and draft-specific nested edits.

- Provider-neutral Agent guidance ablation harness, preregistered task probes and transcript-based reporting protocol.

- Schema field semantics, read-only stale-target recovery hints and executable draft persistence boundaries.

- Staged same-slot digest bindings for consecutive text edits, exact operation schema discovery, compact query output, count-only reference queries and Agent query payload benchmarks.

- Focused operation-family schemas, bounded same-book batch queries, and indexed edit failure context for Agent workflows.
- Guarded package attributes and spine entries, NAV tree edits, nested chapter add/remove, metadata links, nested text ranges, cross-document copy and explicit SVG/cross-format cover replacement.
- Native asset bundles, revision history queries and atomic checkpoint undo.
- Staged preview queries expose pre-finalization digests for dependent edits; schema failures report indexed, bounded diagnostics.

- Six-command JSON CLI; native inspection, metadata, cover, text, node, navigation, chapter, CSS, font and resource operations.
- EPUB 3 creation from TXT, JSON, HTML and XHTML with explicit assets, nested NAV and fixed-layout viewports; bounded document export.
- Ordered transactions, digest-bound previews, explicit source overwrite and output recovery.
- SQLite new-book workspaces with revision-bound editing, native queries, reference diagnostics, backup, restore, interrupted recovery and strict publication.
- Property, architecture, security and EPUBCheck regression tests; synthetic and public EPUB benchmarks.

### Changed

- Reuse spine and manifest resource inventories within a single read-only query batch, preserving independent result rows and digest selection.

- Raise the Hypothesis development dependency minimum to 6.171.0; keep optional fuzzing dependencies out of the default environment.

- Validate batch query contracts before scans, reuse grouped requests, use native element iteration for positional lookup and standard-library pairwise error locations. Apply conservative external reference coverage by default.

- Consolidate duplicate mocked and real publication tests, exercise both layout and legacy repair variants with EPUBCheck, isolate benchmark framework checks from the JVM, and compare canonical and compatibility CSS edits with property tests.

- Share the static hyperlink policy across creation, draft publication and existing-book operations; consolidate CSS replacement reference-impact checks. Make performance and real-book workflows optional; retain deterministic regressions and delegate publication-specific adaptations to the agent.

- Review the upgraded toolchain APIs; clarify Agent and CLI usage, local development, architecture, instruction design and SQLite workspace lifecycle. Remove the historical refactor review from the current documentation tree.

- Refresh the reviewed stable toolchain to uv/uv_build 0.13.14, Ruff 0.17.7, ty 1.4.0 and Hypothesis 6.170.44; retain the verified Python download fallback. Rewrite the README and develop directly on main.

- Route Agent reference loading by task, with operation fields sourced from the live schema and authorization policies retained in the core workflow.

- Reuse bounded parsed XHTML caches and same-target reference pages in read-only batches; preserve static external hyperlinks in existing-book structural checks without permitting external resource loads.

- Follow official stable EPUBCheck releases; manage macOS through Homebrew and verify the latest official release asset digest on Linux. Preserve same-version diagnostic baseline comparisons.

- Refresh the compatible toolchain to Python 3.15.3 and reviewed stable dependency floors; use current Java in CI and a verified temporary uv download catalog fallback.
- Replace deprecated tinycss2 rule/declaration list parsing and use documented ZIP member lookup APIs; retain conservative syntax and archive safeguards.

- Target EPUB 3.3 exclusively with the latest stable official EPUBCheck (minimum 5.4.0); migrate supported EPUB 2 input before publication.
- Consolidate publication safety, split contracts and draft persistence, group native operations and simplify dispatch.
- Bound staged resource edits and memory; reuse in-memory draft snapshots with structural disk fallback.
- Limit CSS and font analysis to inspectable authored facts, static dependencies and local coverage; remove simulated cascade and font-selection logic.
- Run each OS's complete suite once, require EPUBCheck in CI, improve failure and round-trip assertions, report slow tests, retain automatic real EPUB benchmarks.

### Fixed

- Preserve bounded validation error locations alongside structured CLI issues for existing callers.

- Check the raw mimetype header before decompression to retain precise rejection of mismatched local compression on Python 3.15.3.

- Guard unsafe ZIP paths, mimetype headers, input size and digest races, resource collisions and protected publications.
- Preserve source bytes, node tails, URI fragments, supported IDREFs and navigation links during explicit edits.
- Reject ambiguous or unsupported legacy metadata/navigation, uncertain CSS dependencies, invalid font migrations and unresolved candidate references.
- Bind SQLite revisions and approved candidate bytes; handle rollback journals, stale previews and successful publication with cleanup or durability warnings.
- Permit narrowly scoped reference-free scalar CSS replacements and color-only variable expressions without simulating CSS values.

See [benchmark results](benchmarks/README.md) for measured evidence and acceptance history. Earlier development details remain in Git history.
