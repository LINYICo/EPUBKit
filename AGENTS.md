# Development rules

- Do not write comments in any of the project's code.
- Explicit user instructions take precedence over skill guidelines, subject to safety and tool invariants.
- Keep one implementation per responsibility. Prefer standard-library APIs and existing libraries.
- Keep scope proportional to concrete EPUB editing tasks. Prefer inspectable facts and composable explicit edits over bespoke prediction engines, specialized asset production or speculative format support. Do not expand font engineering, CSS computed styling or reading-system simulation; add support only for demonstrated book-editing needs and verified compatibility. Preserve unsupported legal resources unchanged and report limits. Reassess scope before adding modules, operations or dependencies.
- Use Pydantic for business contracts and native resource objects as the sole mutable content source.
- Preserve the source; target EPUB 3.3 for every publication; validate every modified candidate before atomic publication using official EPUBCheck 5.3.0. Do not adopt draft specification rules or upgrade the validator until the target standard is explicitly revised.
- Do not add dependencies, default typography, persistent indexes, or concurrency frameworks without a demonstrated need.
- Use project-local uv environments and latest stable compatible releases. Run Ruff, ty, pytest and Hypothesis; use Memray when profiling.
- Before implementing a new capability or changing a technology/API, verify current official standards, stable releases and upstream API documentation. Prefer maintained public APIs; do not introduce deprecated APIs or obsolete technologies. Record relevant authoritative links and verification date in the tool documentation. Use drafts only where explicitly identified and compatible with the EPUB 3.3 target.
- The Agent maintains documentation in the local repository and on GitHub, including docs/ROADMAP.md and docs/SQLite.md. Craft documentation is maintained by the developer. Do not proactively synchronize or edit Craft; only do so on explicit request. Preserve any separate developer-managed planning document.
- Maintain SQLite-backed new-book creation, editing and persistence in docs/SQLite.md. The new-book draft phase is authorized. Do not introduce a database for existing EPUB editing.

- Agent owns semantic analysis, cleanup selection, editorial changes and optimization decisions within the user's authorization. Python provides observable facts, explicit atomic operations, precondition checks and validation; it does not choose content or automatically delete resources. Use preview for high-risk changes or when review is requested.
