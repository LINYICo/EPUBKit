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
