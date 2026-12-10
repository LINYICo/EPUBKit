# Refactor review

The review compares `review/minimalism-01-08` against baseline `3b1ceb5d5627c8873501021c16d12cd4e67f19ece55caa209cd2c60bf14ecd2a`. The verification below covers runtime `dec451b2280b70bdaa19a5f5e662f29ac61ad304cbc441440318b4a707ae61d4`.

| Stage | Review scope | Acceptance gate |
| --- | --- | --- |
| 01 Correctness and safety | Compact font results, reference-sensitive value edits, Draft reference output, digest diagnostics | Standard/compact/batch parity, negative reference probes, unchanged inputs, rollback |
| 02 Contract simplification | Shared query field policy and exact discovery, request envelope, conditional font/image/prepare schemas | Schema/runtime parity, legacy request compatibility, complete discovery |
| 03 Native editing | Shared document dispatch and text-binding initialization, declaration parsing | EPUB and Draft composition, source/revision/slot guards, staged operation order |
| 04 Reference and resource | Common manifest identity and ID-reference checks, shared removal primitive and stylesheet validation | Keep distinct public scopes, error codes and reference-coverage rules; reject referenced and special assets |
| 05 Feature ablation | Preregistered specialized-query experiments and compatibility-preserving internal consolidation | Complete isolated trials and actual telemetry; no unsupported removal |
| 06 Performance and memory | Release parsed resources at existing flush boundaries, stream style rows, deduplicate identical input checks, lighter exact schema construction, native edit workload | Paired CLI/API and native workloads, Memray evidence; confirm bounded staging and no material regression |
| 07 Legacy compatibility | Exact known XHTML DTD identifier variant, resource/stage-aware diagnostics, existing strict repair path | Synthetic legacy cases and authorized real EPUBs; no unknown entity resolution, invalid container bypass or validation relaxation |
| 08 Final verification | Added regression cases and aligned documentation | Developer review, then Linux/macOS CI, real-book matrix and independent retest |

## Review decisions

All existing public tags and query kinds remain available. No dependencies, SQLite schema or journal policy were changed. No new renderer, automatic editorial decisions, persistent cache, index, or concurrency mechanism was introduced. Existing strict validator and source preservation boundaries are retained. Source-dependent constraints remain in runtime checks; static schema restrictions mirror existing rejection behavior rather than accepting new input. New exact query discovery selects a schema; it does not introduce a tagged query request.

CSS value and declaration replacements share the reference-impact policy. Reference-sensitive edits require complete coverage. Ordinary scalar edits retain their fast path, including supported RGB and HSL expressions and color-only variable expressions with reference-free arguments.

Transactions release parsed objects at existing flush boundaries. Peak live XML and CSS trees can still accumulate before flush. The native edit comparison found effectively unchanged allocation peaks. See the measurements below.

Legacy failures in private Chinese EPUBs are not independently reproduced from the available summaries. The known DTD identifier variation and richer diagnostics are narrowly scoped; no promise is made that all five previously rejected books will publish. Obtain authorized fixtures or minimal reproductions before adding repair rules. Preserve raw input bytes and refuse malformed or unknown structures.

## Review and validation sequence

1. Review the branch diff against the baseline, especially CSS guard changes, query conditional schemas, resource removal, exact discovery, and legacy diagnostics.
2. After approval, run the existing Linux static/regression/performance workflows and macOS checks on the reviewed commit. Run the real-book matrix manually for the branch or after merging. Resolve static errors without weakening contracts.
3. Run new regression cases, compare all query kinds across normal/compact/batch/Draft where supported, and exercise negative guards, rollback and source hashes. Verify latest official EPUBCheck.
4. Compare the native-edit, structural and CLI benchmarks under matched environments. Use Memray separately and report raw pairs, medians, ranges and memory. Revert unhelpful performance candidates.
5. Run the separately preregistered feature and instruction ablation only with real isolated Agent execution and telemetry. Mark missing capability blocked.
6. Use independent Dot retesting and authorized private EPUB fixtures. Require no newly introduced serious defects, no source changes and no regression in supported features before release.

## Verification results

- The local suite passed 583 cases with CPython 3.15.3 and EPUBCheck 5.4.0. [macOS checks](https://github.com/LINYICo/EPUBKit/actions/runs/48540257569) and [Linux static, regression, performance and CLI jobs](https://github.com/LINYICo/EPUBKit/actions/runs/48540257950) passed.
- The [nine-book public EPUB matrix](https://github.com/LINYICo/EPUBKit/actions/runs/48540129521) passed. All nine local source hashes remained unchanged. Six metadata edits passed strict validation, two retained eligible baseline errors under the documented exception, and one was skipped. The EPUB 2 Frankenstein fixture migrated and passed strict validation.
- The native edit benchmark compared the baseline and review runtime on one ARM64 Mac with Memray 1.21.0. Each edit workload used three alternating timing pairs and a separate allocation capture per version. EPUB timings include EPUBCheck. Allocation peaks include fixture setup and exclude the JVM. An edit-only capture for the many-resource EPUB peaked at 23,191,488 bytes on the baseline and 23,189,424 bytes on the review runtime.
- The [feature pilot](../benchmarks/feature-ablation.md#pilot-results) completed all 36 isolated trials with unchanged sources and validated artifacts. All three specialized queries remain available.
- The [guidance pilot](../benchmarks/agent-ablation.md#pilot-results) completed all 18 trials in a fresh registration after the first registration was interrupted by the provider usage limit. Both smaller guidance arms qualified for review. The existing guidance remains in effect.

| Native edits | Median elapsed, baseline | Median elapsed, review | Peak allocation, baseline | Peak allocation, review |
| --- | ---: | ---: | ---: | ---: |
| EPUB, one resource | 1.825 s | 1.817 s | 19.32 MiB | 19.34 MiB |
| EPUB, 50 resources | 2.659 s | 2.540 s | 40.04 MiB | 40.05 MiB |
| Draft, one resource | 0.290 s | 0.287 s | 19.32 MiB | 19.34 MiB |
| Draft, 50 resources | 1.548 s | 1.454 s | 37.62 MiB | 37.63 MiB |
