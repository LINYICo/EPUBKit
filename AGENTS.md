# Development rules

## Scope

- Follow explicit user instructions, subject to safety and tool invariants.
- Keep one implementation per responsibility. Prefer the standard library and existing dependencies; do not write comments in project code.
- Use Pydantic contracts and native resource objects as the sole mutable content representation.
- Agent owns editorial judgment, semantic analysis, optimization and cleanup selection. Python provides facts, explicit operations, guards and validation.
- Extend capabilities only for demonstrated EPUB editing needs. Preserve unsupported legal resources and report limitations. Avoid speculative format support, font engineering, computed CSS, reading-system simulation, default typography, persistent indexes and concurrency frameworks.
- SQLite is authorized for new-book drafts only; existing EPUB editing stays native.

## Safety

- Preserve sources by default; use preview for high-risk edits or requested review.
- Target EPUB 3.3 exclusively. Validate modified candidates using the latest stable official EPUBCheck (minimum 5.4.0) before atomic publication, subject only to the explicit existing-error exception in the tool contract.
- Follow stable validator releases and verify them in CI. Do not adopt draft specification authoring features without explicit revision of the target standard.

## Engineering

- Use project-local uv and latest stable compatible dependencies. Do not install, upgrade or add dependencies without authorization or demonstrated need.
- Verify official standards, stable versions and maintained upstream APIs before introducing capabilities or changing technology; record authoritative links and verification dates in [tool reference](references/tools.md).
- Verify Ruff lint/format, ty, pytest and Hypothesis; use Memray for profiling. Follow the developer's current instruction to use GitHub CI rather than local development tests. Keep automated real EPUB benchmarks.
- Keep [roadmap](docs/ROADMAP.md), [SQLite design](docs/SQLite.md), repository documentation and GitHub in sync. Craft is developer-managed; edit it only on explicit request. Preserve separate developer-managed planning documents.
