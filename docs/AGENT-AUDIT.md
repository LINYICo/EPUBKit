# Agent instruction audit

This document records instruction design and audits of repository guidance, beginning with `0df02ac`. Reviewed 2026-12-10 using [no-prose](https://github.com/cursor/plugins/blob/main/pstack/skills/no-prose/SKILL.md) and [encode lessons in structure](https://github.com/cursor/plugins/blob/main/pstack/skills/principle-encode-lessons-in-structure/SKILL.md).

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

Before removing uncertain guidance, register the task, control and candidate instruction sets, scoring rules and evidence requirements. Use isolated Agent trials with actual transcripts, model identity, token telemetry, source digests and publication validation. Keep uncertain guidance unless evidence supports a change. Live Agent trials, token measurements and ablations are paused until the user explicitly resumes them in an authorized local environment.

The historical guidance pilot completed 18 isolated trials after restarting an interrupted registration. Both smaller guidance arms qualified for review; the existing guidance remained in effect. The separate feature pilot completed 36 trials with preserved sources and validated artifacts; all three specialized queries remain available. See the [guidance protocol and pilot](../benchmarks/agent-ablation.md) and [feature ablation](../benchmarks/feature-ablation.md) for methods and results. Fixture tests and document size alone do not establish Agent outcomes.

## Second deterministic review (2026-12-12)

Baseline: `de860b8a306d4eac8b90c2dea2b367d1c0590deb2eedfea011c823b9223129ce`. Scope: root development/operational instructions and every domain reference. README, design documents, benchmark protocols, sample and license records are supporting documentation; retain their independent value. No uncertain guidance or tool capabilities were removed by unmeasured token claims.

| File | UTF-8 bytes before | After |
| --- | ---: | ---: |
| AGENTS.md | 2251 | 2064 |
| SKILL.md | 3457 | 2480 |
| references/accessibility.md | 3720 | 3730 |
| references/content.md | 3217 | 3217 |
| references/drafts.md | 2205 | 1712 |
| references/environment.md | 6790 | 6866 |
| references/fonts.md | 2383 | 2304 |
| references/publication.md | 2405 | 2405 |
| references/resources.md | 3142 | 3142 |
| references/standards.md | 9118 | 9118 |
| references/structure.md | 2761 | 2761 |
| references/styles.md | 2939 | 2939 |
| references/tools.md | 5170 | 4172 |
| references/transactions.md | 6101 | 5688 |
| Total | 55659 | 52598 |

Consolidated exact schema constraints, cache implementation details, guide indexing, repeated font binding and Draft checkpoint fields. Kept the discovery selector/request distinction, digest semantics, approval and source protection, preview and recovery workflow, editorial/legal judgment and domain limits. Operational resource limits remain available to isolated skill users and are checked against code definitions. Architecture checks cover literal operation references against live discovery, local document links and ordinary Markdown heading anchors, exact guide coverage, production prose comments and selected aliased and keyword-form persistence imports; their probes test invalid names, missing links, comments and forbidden imports. These checks are not a general static analyzer or proof of Agent adherence. The broader project comment policy remains because the source check covers production Python only.

The table measures authored bytes, not prompt tokens, and excludes this audit record and supporting docs. No live Agent evaluation was run. Future pruning of uncertain guidance requires blinded ablation; the safety root remains outside pruning.
