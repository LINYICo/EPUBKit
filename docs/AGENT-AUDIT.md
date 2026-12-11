# Agent instruction audit

This document records the instruction design and the historical audit of repository guidance at `0df02ac`. Reviewed 2026-12-10 using [no-prose](https://github.com/cursor/plugins/blob/main/pstack/skills/no-prose/SKILL.md) and [encode lessons in structure](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-encode-lessons-in-structure/SKILL.md).

## Instruction design

| Layer | Responsibility |
| --- | --- |
| [AGENTS.md](../AGENTS.md) | Development policy, scope, architectural boundaries and authorization |
| [SKILL.md](../SKILL.md) | Agent workflow, judgment, approval and recovery |
| [Tool reference](../references/tools.md) | Shared query, digest and position semantics; links to task-specific guidance |
| Live schemas | Operation names, field types, defaults and static constraints |
| Runtime guards and tests | Source-dependent preconditions, safety checks and architecture enforcement |

Load guidance according to the task. A schema is authoritative for the request shape; it cannot establish whether an edit is appropriate or authorized.

## Audit decisions

| Instruction class | Treatment |
| --- | --- |
| Repeated contract fields | Discover exact or family schemas; retain conditional and source-dependent semantics. |
| Implementation facts | Keep cache sizes, limits and dispatch details in code or design documents. |
| Enforceable constraints | Encode in contracts, guards or architecture tests; prove enforcement with a failing probe. |
| Recoverable failures | Return bounded diagnostics and read-only recovery queries; retain rollback and approval rules. |
| Editorial and legal judgment | Retain guidance on typography, font rights, visual quality and untrusted publication content. |
| Operational policy | Retain source overwrite, baseline-error approval, stable validator, environment authorization and ownership rules. |

## Historical measurement

| UTF-8 bytes | Before | After |
| --- | ---: | ---: |
| AGENTS.md | 2,157 | 1,757 |
| SKILL.md | 5,803 | 2,945 |
| Tool reference entry | 32,900 | 3,702 |
| Tool reference and new guides | 32,900 | 27,907 |
| Total scoped instructions and references | 40,860 | 32,609 |

This is a 20.2% reduction in authored bytes across the original scope, not a measurement of actual Agent prompt tokens or success. Later changes include exact nested Draft discovery and stronger experimental evidence checks; the table is not a measurement of the current tree.

## Evaluation

Before removing uncertain guidance, register the task, control and candidate instruction sets, scoring rules and evidence requirements. Use isolated Agent trials with actual transcripts, model identity, token telemetry, source digests and publication validation. Keep the current guidance unless the evidence supports a change.

The historical guidance pilot completed 18 isolated trials after restarting an interrupted registration. Both smaller guidance arms qualified for review; the existing guidance remained in effect. The separate feature pilot completed 36 trials with preserved sources and validated artifacts; all three specialized queries remain available. See the [guidance protocol and pilot](../benchmarks/agent-ablation.md) and [feature ablation](../benchmarks/feature-ablation.md) for methods and results. Fixture tests and document size alone do not establish Agent outcomes.
