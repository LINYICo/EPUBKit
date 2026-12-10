# Changelog

## Unreleased — 0.1.0 development

### Fixed

- Pin official EPUBCheck 5.3.0 for the EPUB 3.3 target; reject incompatible validator reports.
- Add explicit interrupted draft recovery, concise operation-specific CLI validation, and correct stale tool documentation.
- Permit reference-free nested scalar declaration replacement without an unrelated whole-book scan; allow color-only CSS variable expressions while retaining conservative URI analysis.

### Added

- Draft cross-document node moves and guarded flat chapter split/merge reuse native EPUB migration and verify references before SQLite commit.

- SQLite draft backup and non-overwriting restore, persistent data integrity checks and digest-bound draft publication previews using the existing approval mechanism.

- Shared creation support for licensed font resources and additional Dublin Core metadata; draft font queries, explicit asset removal and unpublished snapshot reference diagnostics.

- Draft-native text, node and CSS queries and precise edits reuse the existing resource editors without intermediate EPUB creation.

- Initial SQLite new-book draft workspace with revision-bound batch edits, paged queries, persisted XHTML and assets, and strict publication through the existing builder. Existing EPUB editing remains unchanged.

- Six-command CLI with JSON contracts and environment diagnostics.
- EPUB 2/3 metadata, cover, content and navigation queries and edits.
- EPUB 3 publication creation from text, static HTML/XHTML, raster images and CSS.
- Simple chapter structural operations, static references, explicit resource and CSS CRUD.
- Font inspection, coverage, conservative subsetting, replacement and embedding.
- Prepared publication transactions with digest-bound approval, abort and expiry.
- Real EPUBCheck integration tests, macOS runtime smoke test and Memray synthetic/real-publication benchmarks.

### Changed

- Remove duplicate Linux test runs, label EPUBCheck integration tests, require the validator in CI, improve property and rejection assertions, and remove obsolete fixture branches. Temporarily make real-book benchmarking manual-only.

- Reuse in-memory draft snapshots for structural edits and reference queries, retaining disk fallback at the staged-memory limit. Add a paired draft structure benchmark and no-materialization regression checks.

- Derive operation tags from Pydantic contracts for CLI dispatch and discovery; share query validation below the application engine, flatten query dispatch, and reuse transaction document-editor initialization. Add regression tests for dependency boundaries and operation discovery.

- Group native content, CSS, font and resource operations into cohesive packages and move creation/export into the publication package. Share CSS syntax and font Unicode-range parsing independently of higher-level editors; coordinate cross-document node moves with chapter structure operations.

- Split draft persistence, native resource operations, snapshots and orchestration into the `draft` package; organize Pydantic contracts into the `models` package while preserving existing public imports and request schemas. No SQLite schema migration.

- Extract shared output safety, validation and atomic publication from existing-book transactions into `publication.atomic`; keep publication behavior and request contracts unchanged.

- Share case-insensitive resource destination collision checks across manifest additions and renames, including file/directory conflicts. Preserve case-only renames when no other member conflicts. Share metadata target matching and reject blank required title or language values.

- Guard uncertain external CSS fragment scope consistently for anchor renames and reference-aware chapter splits, merges and cross-document node moves, using declared stylesheet media type rather than filename extensions.

- Validate original legacy navigation URIs before parsing and share strict fragment decoding across migration, reference scanning and chapter edits. Preserve valid encoded anchors and report unsupported legacy URIs before publication.

- Shared bounded external stylesheet serialization across direct CSS edits, resource relocation and font reference migration; reject oversized rewrites before publication.

- Broadened Linux and public EPUB benchmark workflow triggers to all source, test, benchmark and dependency changes. Top-level real-book profiling failures now exit nonzero; per-operation coverage diagnostics remain in the report.

- Validate query argument combinations before opening the EPUB; share input fingerprint verification and publication result handling across creation, editing and preview commit. Reuse XHTML parsing checks and read the exported original XHTML member only once.

- Shared chapter target guards and node report pagination across XHTML and package metadata. Moved navigation query execution to the navigation module while preserving public query contracts.

- Skipped empty archive staging, centralized structural validation dispatch, and moved complete-reference validation to the resource scanner without allocating unused query rows. Collect XHTML IDs only for stylesheet scope analysis; use the shared relative URI builder for resource relocation.

- Consolidated XML node removal with source-tail preservation and bounded XML serialization across content, metadata, chapter creation, resource relocation and font reference edits. Added rollback regressions for oversized XML and chapter boundaries.

- Consolidated the remaining media and variable-reference helpers into cascade analysis, reused the validated node path and selected the baseline declaration once per depth. Font coverage now inspects the selected resource batch with one protection check and aggregates coverage in one pass. Public query contracts remain unchanged.

- Removed literal CSS shorthand expansion and the effective_value field. Relevant font/background/all declarations remain raw candidates with partial diagnostics and no resolved longhand value. Font usage reports explicit font-family names only.
- Shared read-only CSS rule traversal between declaration inventory and selector dependency queries, preserving separate grouping support and edit/reference safety checks.

- Removed cascade layer priority simulation and device media feature evaluation. Conditional/layered matches keep authored context and precedence_unknown; the simple baseline excludes those candidates. MediaContext now accepts only media_type, and layer_order is removed.
- Font usage reports the union of authored family candidates without choosing a winning declaration. Local face/cmap coverage remains explicit and bounded.

- Replaced recursive CSS custom property evaluation with direct variable dependency facts. Variable-dependent candidates retain original declarations, report partial coverage and leave resolved_value unset. The Agent locates definitions through style_inventory. Existing style edits and reference checks remain available.
- Reordered development into CSS/font simplification, core EPUB editing, real-book acceptance and demand-driven extensions.

- Reduced font scope to publication editing: removed font.instantiate, descriptor ranking, simulated fallback and composite selection; retained font facts, local coverage, supported subsets, wrapper conversion and guarded CSS/resource synchronization. The pre-release schema intentionally drops the corresponding speculative fields. Existing EPUB font bytes are unaffected by this refactor.
- Reprioritized the roadmap around real-book compatibility, content and navigation editing, references, validation and bounded resource management. No new reader or font-engine features without demonstrated book-editing demand.

- Agent owns editorial, cleanup and optimization decisions; Python executes explicit operations and verifies invariants.
- Unified regular-file input reads, sized to actual input length instead of maximum allocation.
- Shared chapter merge reference scan and deduplicated input fingerprints; reused native DOM and CSS parsing where safe.
- Reduced redundant candidate hashing and node serialization.
- Consolidated documentation and made static checks run before long integration jobs.

### Security

- Bounded archive entries, expanded size, XML/CSS/input/request/report reads, reference counts and CSS nesting.
- Reject unsafe ZIP paths, special members, malformed mimetype local headers, unsupported DTDs/entities, duplicate IDs and protected edits.
- Preserve source and no-overwrite publication; verify inputs and candidate digests, including symlink retargeting and output races. Prepared commits distinguish published output from post-publication cleanup failure.
- Conservative static coverage and validator severity handling; known unsupported structures fail rather than being silently rewritten.

### Verification

- Baseline CI 48058953921: 152 tests, Ruff, ty, smoke and Memray passed.
- CI 48064468488: 166 tests and smoke/Memray passed; Ruff reported two import-format errors, corrected in f5e2ab8. CI 48066105789 subsequently passed all checks with 166 tests; CI 48066357429 passed all checks with 168 tests after source identity fixes.
- Synthetic baseline cumulative allocations 1.943 GB, peak 48.271 MB; after optimization 240.347 MB and 15.073 MB. See benchmarks/README.md for scope and caveats.
- Real-publication benchmark workflow introduced; do not infer sample compatibility or release readiness until its actual results are recorded.

No release tag has been created. Known limitations are documented in references/tools.md.

### Transaction integration (unreleased)

- Ordered structural, asset and font edits share a bounded staged archive view and one final package write.
- Added explicit source overwrite authorization, directory sync, hash-based recovery and targeted expired-preview pruning.
- Added opt-in exact existing-error comparison with unchanged resource checks; baseline exceptions never claim full validation.
- First real-book benchmarks completed read-only queries; both Gutenberg originals failed EPUBCheck, so actual write compatibility remains unverified.

### EPUB 3.3 target policy

- EPUB 2 retained only as a migration input; writes target EPUB 3.3 (OPF 3.0). Added guarded NCX-to-NAV and selected metadata migration. Strict candidate validation required for upgrade. Empty edit list supports migration-only requests.
- Reuse hardened XML parser within a reference scan and defer CLI model imports until command execution. Performance impact requires same-environment measurement.

- Canonical mimetype recovery for safely readable archives; automatic EPUB 2 migration with recognized XHTML DOCTYPE normalization, XPath node selection, independent acceptance properties, and verified Ruff formatting baseline.
- Same Linux runner profile recorded CLI help median 252.31 to 133.20 ms, Memray peak 18.833 to 15.240 MB. See benchmark caveats.

- Added metadata node queries and guarded plain DC/property metadata CRUD, identifier replacement with associated NCX UID update, NAV section queries and label changes, and narrower conservative CSS selector analysis.
- Added metadata migration/identifier and reference selector regression cases. The new docs/ROADMAP.md tracks implemented and remaining features by Agent and underlying tools.

- Expanded resource relocation to declared static XML/CSS/font resources with outgoing URI rebasing, and added guarded XHTML anchor renaming with static fragment migration. Tests and full acceptance pending.

- Added nested CSS rule and declaration editing, inline attribute editing, same-document node moves/copies and cover declaration management; new regression tests pending complete acceptance.

- Added explicit IDPF font obfuscation inspection and license-bound removal; unknown encryption and signed books remain unsupported. New integration cases pending acceptance.

- Added structured JSON text-block import, explicit NAV nesting and all-fixed-layout XHTML creation with per-page viewport metadata. New integration cases pending acceptance.

- Added explicit static XHTML Head editing, href/src edits and bounded TXT/HTML/XHTML/JSON content export with loss reporting. No implicit asset collection or output overwrite.

- Added explicit image and embedded font conversion into new manifest resources; authorized resize/loss reporting, guarded unused font removal and streaming JSON export.
