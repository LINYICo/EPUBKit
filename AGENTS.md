# Development rules

- Do not write comments in any of the project's code.
- Explicit user instructions take precedence over skill guidelines, subject to safety and tool invariants.
- Keep one implementation per responsibility. Prefer standard-library APIs and existing libraries.
- Use Pydantic for business contracts and native resource objects as the sole mutable content source.
- Preserve the source; target EPUB 3.3 for every publication; validate every modified candidate before atomic publication.
- Do not add dependencies, default typography, persistent indexes, or concurrency frameworks without a demonstrated need.
- Use project-local uv environments and latest stable compatible releases. Run Ruff, ty, pytest and Hypothesis; use Memray when profiling.
- Maintain docs/ROADMAP.md with implemented and pending features separated by Agent and underlying tools. Update only verified scope; preserve the separate user-managed planning document.

- Agent owns semantic analysis, cleanup selection, editorial changes and optimization decisions within the user's authorization. Python provides observable facts, explicit atomic operations, precondition checks and validation; it does not choose content or automatically delete resources. Use preview for high-risk changes or when review is requested.
