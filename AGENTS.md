# Development rules

- Do not write comments in any of the project's code.
- Explicit user instructions take precedence over skill guidelines, subject to safety and tool invariants.
- Keep one implementation per responsibility. Prefer standard-library APIs and existing libraries.
- Use Pydantic for business contracts and native resource objects as the sole mutable content source.
- Preserve the source; target EPUB 3.3 for every publication; validate every modified candidate before atomic publication.
- Do not add dependencies, default typography, persistent indexes, or concurrency frameworks without a demonstrated need.
- Use project-local uv environments and latest stable compatible releases. Run Ruff, ty, pytest and Hypothesis; use Memray when profiling.
- The Agent maintains documentation in the local repository and on GitHub, including docs/ROADMAP.md and docs/SQLite.md. Craft documentation is maintained by the developer. Do not proactively synchronize or edit Craft; only do so on explicit request. Preserve any separate developer-managed planning document.
- Record future SQLite-backed new-book creation, editing and persistence in docs/SQLite.md as pending; do not implement it until that phase is authorized. Do not introduce a database for existing EPUB editing.

- Agent owns semantic analysis, cleanup selection, editorial changes and optimization decisions within the user's authorization. Python provides observable facts, explicit atomic operations, precondition checks and validation; it does not choose content or automatically delete resources. Use preview for high-risk changes or when review is requested.
