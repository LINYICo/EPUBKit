# Development rules

- Do not write comments in any of the project's code.
- Explicit user instructions take precedence over skill guidelines, subject to safety and tool invariants.
- Keep one implementation per responsibility. Prefer standard-library APIs and existing libraries.
- Use Pydantic for business contracts and native resource objects as the sole mutable content source.
- Preserve the source and EPUB version; validate every modified candidate before atomic publication.
- Do not add dependencies, default typography, persistent indexes, or concurrency frameworks without a demonstrated need.
- Use project-local uv environments and latest stable compatible releases. Run Ruff, ty, pytest and Hypothesis; use Memray when profiling.
- Do not change the user-managed ROADMAP.
