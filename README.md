# EPUBKit

An agent-first EPUB processing toolkit for macOS. The Agent decides what to change; the Python engine provides precise queries, explicit atomic operations, precondition checks and EPUBCheck validation.

## Capabilities

| Area | Supported scope |
| --- | --- |
| Inspection | EPUB 3.3 single-rootfile packages; EPUB 2 input inspection and migration, metadata, cover, manifest, Spine, NAV/NCX, static references |
| Metadata and cover | Dublin Core fields, guarded metadata node CRUD and refinements, identifier replacement; existing declared raster cover replacement |
| Content | Literal XHTML text search/replacement, XPath node selection, editable body/head node operations, static attribute editing and guarded anchor rename including statically resolved shared/imported CSS |
| Structure | Spine permutation, NAV TOC, landmarks and page-list label edits and legacy NCX migration; flat EPUB 3 chapter add/remove; opt-in linked split/merge, nested NAV and supported NCX synchronization |
| CSS | Static selector and dependency queries, external/embedded/inline declaration editing, supported nested rules, bounded authored style candidates with raw shorthand declarations, conditions, layer labels and variable dependencies |
| Fonts | Single-font metadata/licensing/character coverage, explicit embedding/replacement/removal, guarded IDPF obfuscation handling, supported wrapper conversion and conservative subset with reference/range synchronization |
| Resources | Bounded byte reads, image/CSS asset CRUD, guarded declared resource relocation and unused raster candidates |
| Creation | Reflowable or explicit fixed-layout EPUB 3.3 from TXT, text-block JSON, static HTML/XHTML; explicit images, CSS, cover and NAV depth |
| Transactions | Ordered staged edits across structural/resource operations, prepare/commit/abort |

## Install

Read [environment setup](references/environment.md). Use project-local uv, the latest stable compatible Python and dependencies, and Homebrew-managed uv and Java, and the pinned official EPUBCheck 5.3.0 distribution. Do not change the environment without authorization.

## Use

Read [SKILL.md](SKILL.md) and [the tool reference](references/tools.md). Discover the current schemas instead of guessing parameters.

    .venv/bin/epubkit doctor --smoke
    .venv/bin/epubkit tools --schema
    .venv/bin/epubkit inspect book.epub --digest
    .venv/bin/epubkit query request.json
    .venv/bin/epubkit execute plan.json
    .venv/bin/epubkit validate book.epub

The engine preserves original inputs by default, checks the requested preconditions, and validates modified candidates before publishing to a distinct new path. Editing the original path requires explicit `overwrite_source` authorization and its matching SHA-256. Prepare returns an unpublished, unvalidated candidate for review. Commit validates the approved bytes before publication. No default typography, automatic editorial cleanup or arbitrary content selection is imposed.

Content export supports TXT, JSON and single-document HTML/XHTML with explicit loss reports.

## Limits

General navigation surgery, unrestricted anchor migration, computed styles, arbitrary resource types, advanced mixed fixed-layout creation, signed/encrypted book editing, and specialist font engineering (including font instancing, reader fallback/selection simulation and rendering) are outside the supported scope. Static reference checks can refuse otherwise valid complex books. EPUBCheck does not guarantee reader rendering. See the [tool reference](references/tools.md) for precise restrictions.

## Development and validation

Keep development centered on concrete book-editing tasks. See the scope and deferred items in the ROADMAP before expanding a capability. See [architecture](docs/ARCHITECTURE.md) for the refactoring plan. The Agent maintains local repository and GitHub documentation; the developer maintains Craft documentation. See [ROADMAP](docs/ROADMAP.md), [SQLite](docs/SQLite.md), [AGENTS.md](AGENTS.md), [CHANGELOG.md](CHANGELOG.md), [environment setup](references/environment.md) and [benchmark notes](benchmarks/README.md). Run Ruff, ty and pytest in the verified environment; use the existing Hypothesis and Memray development tools as needed. CI runs on macOS and includes actual EPUBCheck integration tests. Benchmark results are measurements, not universal performance guarantees.

## License

MIT. Third-party dependencies and test publications retain their own licenses.

EPUB 3.3 is the sole write target (OPF `version="3.0"`). Legacy EPUB 2 input is inspected and upgraded before final publication; an empty edit list requests migration alone. Existing source-located edits are applied before migration so that original digests and NCX paths remain meaningful. The initial migration supports local NCX TOC, page lists, mapped guide landmarks, cover and selected metadata refinements; unsupported legacy constructs or strict validation failures stop without publishing. For EPUB 3-only operations, migrate first and re-query the output. Read-only inspection does not mutate books. An authorized existing-error exception applies only to EPUB 3 inputs and does not imply full conformance.

The normal write path repairs a misplaced/compressed mimetype only when its original bytes and ZIP headers can be safely verified; use inspect --repairable and query repairable=true to inspect that limited input class. Incorrect or missing mimetype bytes, unsafe paths and protected input still fail. Set repair_mimetype=false to require canonical input packaging.

Explicit asset operations include raster conversion/resize and embedded font container conversion into new resources, retaining originals until explicitly edited or removed.
