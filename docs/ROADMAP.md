# Roadmap

EPUBKit targets EPUB 3.3, native existing-book editing and SQLite-backed new-book drafts. See [README](../README.md) for capabilities and [architecture](ARCHITECTURE.md) for implementation.

## Completed

- [x] Strict EPUB 3.3 publication and guarded EPUB 2 migration.
- [x] Native ordered edits, preview/approval, explicit asset and font operations.
- [x] Conservative CSS and font analysis without reader simulation.
- [x] SQLite workspace, native edits, structural operations, backup and recovery.
- [x] Five-stage architecture simplification, bounded draft snapshots and CI regression coverage.
- [x] Remove duplicate CI test execution; retain complete Linux/macOS suites and automatic public EPUB benchmarks.

## Open work

| Priority | Item | Acceptance |
| --- | --- | --- |
| P0 | Independent delivery revalidation | Repeat the 28-book acceptance set, including the five private legacy samples only in an authorized environment; preserve hashes and distinguish strict validation, existing-error exceptions, safe rejection and skips. |
| P0 | Interrupted draft recovery | Independently reproduce the large-transaction interruption and recovery scenario three times; verify last committed revision and integrity. |
| P0 | EPUB 3.3 compatibility | Recheck Chinese book cases and legacy migration against the latest stable official EPUBCheck; report exact remaining errors. |
| P1 | Reader acceptance | Inspect mixed Chinese/English fonts, complex navigation, chapter migration, asset optimization and fixed-layout output in an independent reader. |
| P0 | Security and transactions | Expand independent malformed archive, resource pressure, entity, external URI, protection, validator termination, concurrent process and crash durability checks. |
| P1 | Core compatibility | Verify complex metadata/refinements, covers, footnotes, nested ranges, multilevel navigation, CSS selectors/IDREFs, resource deduplication and fallback chains in actual tasks. |
| P1 | Distribution and Agent acceptance | Verify fresh macOS setup, wheel build/install, licenses, independent regression scripts and full agent planning/recovery/reporting. |
| P1 | Creation and export | Independently exercise TXT/JSON/HTML/XHTML imports/exports, reflowable and fixed-layout creation. |
| P1 | Draft scale | Assess large assets and long revision sequences; evaluate history/undo, schema migration, indexes or WAL only on evidence. |
| P2 | Feature extensions | Evaluate multi-rootfile selection, mixed layout, SVG/MathML, cross-format/SVG covers, extended metadata, asset-bundled export, other licensed font obfuscation and input conversion only for concrete tasks. |
| P2 | Release | Publish a formal release after delivery acceptance; maintain compatibility and measured performance. |

The prior acceptance defects (SQL-REC-01, FMT-S04, FMT-V02, FMT-C03 and DOC-DIVERGENCE) require independent revalidation. Scope expansion must not recreate reader simulation or professional font engineering.

## Scope exclusions

No existing-book database import, automatic content cleanup, arbitrary resource editing, DRM removal, signature rewriting, reader layout simulation, computed CSS, professional font production or unsupported mixed-layout authoring. Preserve legal unsupported resources and report blockers.

## Acceptance baseline

- Independent acceptance at `1cd51bf`: 408 project tests; 28 original EPUB hashes unchanged; 395 independent checks (308 PASS, 66 SAFE_REJECT, 2 BASELINE_EXCEPTION, 3 FAIL, 16 other). Delivery conclusion: FAIL. Subsequent fixes address the reported validator, draft recovery, CSS and contract issues; independent revalidation remains open.
- `77a38c1`: [Linux](https://github.com/LINYICo/EPUBKit/actions/runs/48458609140), [macOS](https://github.com/LINYICo/EPUBKit/actions/runs/48458609100) and [five public samples](https://github.com/LINYICo/EPUBKit/actions/runs/48458609194) passed; 441 tests on each OS.
- `93ea021`: [optimized Linux CI](https://github.com/LINYICo/EPUBKit/actions/runs/48460990851), 441 tests passed without skips.
- `51b7622`: [Linux](https://github.com/LINYICo/EPUBKit/actions/runs/48461905666), [macOS](https://github.com/LINYICo/EPUBKit/actions/runs/48461905565) and [real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48461905528) all passed after restoring automatic sample tests.
- Current CI: [Checks](https://github.com/LINYICo/EPUBKit/actions/workflows/check.yml), [Cloud verification](https://github.com/LINYICo/EPUBKit/actions/workflows/cloud-verification.yml), [Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/workflows/real-books.yml).

CI does not replace independent delivery or reader acceptance. Local development tests are currently deferred; GitHub CI remains active.
