# Agent instruction audit

Scope: repository instructions and the main tool reference at `0df02ac`. Method: [no-prose](https://github.com/cursor/plugins/blob/main/pstack/skills/no-prose/SKILL.md) and [encode lessons in structure](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-encode-lessons-in-structure/SKILL.md), reviewed 2026-12-10.

| Class | Examples | Decision and authority |
| --- | --- | --- |
| Repeated contract fields | Operation names, types, required fields, defaults | Remove key-field tables; discover Pydantic contracts with `tools --schema`. Preserve conditional semantics, digest meaning and query interpretation. |
| Repeated implementation facts | Cache sizes, batch limits, operation dispatch | Remove unnecessary agent-facing restatement; implementation and tests are authoritative. |
| Mechanically enforceable | Native layers must not import SQLite or draft persistence | Enforce via architecture test and violation probes. Retain the architectural rationale in design documentation. |
| Recoverable errors | Stale targets and draft revision | Emit read-only query hints; preserve explicit review, rollback and authorization semantics. |
| Irreducible judgment | Font rights, source overwrite, baseline approval, injected publication text, visual quality | Retain in the core workflow or appropriate guide. |
| Operational policy | Stable EPUBCheck, GitHub CI, environment authorization, scope and Craft ownership | Retain. Runtime checks cannot establish all authorization or external policy facts. |

| UTF-8 bytes | Before | After |
| --- | ---: | ---: |
| AGENTS.md | 2157 | 1757 |
| SKILL.md | 5803 | 2945 |
| Tool reference entry | 32900 | 3702 |
| Tool reference including new guides | 32900 | 27907 |
| Total scoped instructions and references | 40860 | 32609 |

These bytes measure authored documents, not actual prompt tokens. Environment, README, architecture, SQLite design and benchmark documentation retain their distinct purposes. No agent outcome or blinded ablation result is claimed. See [trial protocol](../benchmarks/agent-ablation.md) before removing any remaining uncertain guidance.

The size comparison above records the original audit snapshot. Subsequent review adds exact nested Draft discovery and stronger experimental evidence checks; it is not a new measurement of the whole documentation tree.
