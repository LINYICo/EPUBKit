# Architecture refinement

Baseline: `436293e`. Preserve the Agent-first modular monolith, the public CLI, JSON schemas, error codes, EPUB 3.3 target, native content representation, and SQLite new-book workspace. No new runtime dependencies.

## Stages

1. Shared publication boundary: extract output safety, validation and atomic publication from existing-book transactions; update callers and regression test seams.
2. Draft and contract boundaries: isolate SQLite persistence, draft contracts, and snapshot orchestration; split large Pydantic contracts by responsibility while retaining their public imports.
3. Native operations: organize cohesive content, CSS, font and resource modules; remove dependency cycles by moving shared primitives or coordinating cross-domain edits explicitly.
4. Dispatch and verification: simplify only redundant branching, preserve ordered edits and flush semantics, add targeted architecture regression checks.
5. Measured optimization: assess in-memory draft snapshots against real-book benchmarks; assess reproducible dependency resolution and update documentation based on verified results.

Each stage should be an independently reviewable commit. Run Ruff, ty, the full pytest suite, EPUBCheck integration, and relevant benchmarks before accepting behavior changes. Record actual CI results; passing an earlier commit does not validate a later commit. Avoid speculative abstractions and preserve all existing safety constraints.

## Dependency direction

CLI dispatches application operations. Existing-book transactions and SQLite drafts reuse native resource editing and shared publication. Publication validation and atomic filesystem output are independent of existing-book transaction dispatch. Pydantic contracts are shared; native EPUB resources remain the only mutable content representation.

## Stage 2 layout

- `models/base.py`: strict base contract, shared types and errors.
- `models/edit.py`: editing operations and request.
- `models/query.py`: inspection and query contracts.
- `models/publication.py`: creation and export contracts.
- `models/results.py`: publication results, inspection summary and preview contracts.
- `draft/contracts.py`: workspace requests and editing contracts.
- `draft/store.py`: SQLite schema, connection lifecycle, revision checks, persistence, integrity and recovery.
- `draft/native.py`: per-resource import, query and editing through native EPUB operations.
- `draft/snapshot.py`: consistent snapshots, structural edits, reference diagnostics and publication.
- `draft/service.py`: draft request orchestration and schema discovery.

Both packages preserve their existing public import paths through explicit exports. SQLite schema version and SQL statements remain unchanged. The first-stage macOS and Linux checks passed; four real EPUB samples passed and the Moby Dick job was cancelled. Stage 2 requires its own verification.

## Stage 3 layout

Native editing is grouped by responsibility under `tools/content/`, `tools/css/`, `tools/fonts/` and `tools/resources/`. The publication builder and exporter now live alongside the atomic output boundary in `publication/`. Metadata, navigation and EPUB 2 migration remain individual modules.

CSS serialization and token validation are shared through `tools/css/syntax.py`, so reference scanning and XHTML editing no longer depend on stylesheet editing. Cross-document node movement belongs to chapter structure operations, rather than the lower-level document editor. Font Unicode-range parsing is shared by usage and migration without importing the usage scanner from migration. Internal Python module paths changed; CLI names, JSON schemas, SQLite storage, and operation semantics are preserved by design. Stage 2 core macOS and Linux checks passed; three real EPUB jobs were cancelled. Stage 3 requires independent CI verification.

## Stage 4 dispatch and boundaries

- Discover operation tags from Pydantic Literal fields for CLI execution and tool discovery. Preserve the existing operation order and validation errors for public requests.
- Share query argument validation at the contract layer; native draft queries no longer import the application engine.
- Separate archive lifecycle and query dispatch; preserve source digest verification and lazy imports.
- Reuse transaction document editor initialization while retaining resource flush boundaries, ordered edits and strict publication validation.
- Test dependency boundaries for low-level CSS, document editing, reference scanning, font ranges and atomic publication, plus operation discovery compatibility.

Stage 3 static, migration, performance, macOS and real EPUB checks passed on the correction commit; Linux regression was still running when stage 4 was prepared. Stage 4 must pass independent CI before performance changes.

## Stage 5 measured optimization

Draft structural edits now share the existing in-memory snapshot construction used by reference queries. Ordinary split, merge and cross-chapter movement avoid two temporary EPUB builds and intermediate input files, while retaining both snapshots, digest checks, resource validation and the final reference scan in the same SQLite transaction. Oversized structural snapshots fall back to a temporary ZIP at the existing staged-memory limit. Actual publication and preview retain their validated atomic filesystem output. No SQLite schema or runtime dependency changes.

Regression tests prohibit intermediate materialization for normal draft structural operations. The same-runner draft benchmark compares the stage 4 implementation against stage 5; no runtime or peak-memory improvement is claimed before results. The existing latest-compatible dependency policy is retained rather than committing a lockfile without authorization; CI logs record resolved versions, and paired benchmarks use the same environment.

## Test verification refinement

All three workflows passed at `77a38c1`: 441 tests on Linux and macOS, 57 repeated focused regression cases, 276 repeated migration cases, synthetic benchmarks and all five public sample jobs. The draft benchmark measured split and merge medians of 284.43 and 283.16 ms versus 308.33 and 306.83 ms, with cumulative allocations of 1.074 GB versus 2.032 GB and peak allocations of 23.836 MB versus 23.574 MB. See [Cloud verification](https://github.com/LINYICo/EPUBKit/actions/runs/48458609140).

Run the entire suite once per operating system. Linux retains independent static and performance jobs. Migration tests remain part of the full suite. Explicit `epubcheck` markers distinguish external-validator cases; CI requires the executable, reports skip reasons and records the slowest tests. Mocked validator and real validator cases serve distinct purposes and remain separate. Public real-book benchmarking runs automatically on relevant main-branch changes and supports manual dispatch. Local development tests are deferred; GitHub CI remains the verification environment.

The optimized Linux suite at `93ea021` passed all 441 cases in 288.56 seconds with no skips ([CI](https://github.com/LINYICo/EPUBKit/actions/runs/48460990851)). Before optimization, the full suite took 446.76 seconds and the redundant focused runs added 545.81 seconds of test execution across jobs. The full-suite timing is observational across separate runs; eliminating repeated cases is deterministic.
