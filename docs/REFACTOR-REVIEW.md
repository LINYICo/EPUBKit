# Refactor review

Baseline: `3b1ceb5d5627c8873501021c16d12cd4e67f19ece55caa209cd2c60bf14ecd2a`. Review branch: `review/minimalism-01-08`. This is a code review candidate, not a verified release. Tests, profiling and isolated trials require developer approval before execution.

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

The CSS value-edit guard is intentionally stricter for reference-sensitive changes, matching the structural declaration path. Affected books with incomplete reference coverage may now reject a modification that previously reached EPUBCheck. The safer failure is intentional and must be reviewed. Ordinary scalar edits retain their fast path.

Releasing parsed objects at existing flush boundaries is a candidate allocation improvement, not an enforced heap budget; peak live XML/CSS trees can still accumulate before flush. Do not impose a new hard limit or cache policy until representative profiling establishes a need and compatibility is reviewed. The benchmark includes a many-resource workload and repeated same-resource edits. The previously observed large CLI slowdown was not reproduced in prior paired CI; no new result is claimed here.

Legacy failures in private Chinese EPUBs are not independently reproduced from the available summaries. The known DTD identifier variation and richer diagnostics are narrowly scoped; no promise is made that all five previously rejected books will publish. Obtain authorized fixtures or minimal reproductions before adding repair rules. Preserve raw input bytes and refuse malformed or unknown structures.

## Review and validation sequence

1. Review the branch diff against the baseline, especially CSS guard changes, query conditional schemas, resource removal, exact discovery, and legacy diagnostics.
2. After approval, run the existing Linux static/regression/performance workflows and macOS checks on the reviewed commit. Run the real-book matrix manually for the branch or after merging. Resolve static errors without weakening contracts.
3. Run new regression cases, compare all query kinds across normal/compact/batch/Draft where supported, and exercise negative guards, rollback and source hashes. Verify latest official EPUBCheck.
4. Compare the native-edit, structural and CLI benchmarks under matched environments. Use Memray separately and report raw pairs, medians, ranges and memory. Revert unhelpful performance candidates.
5. Run the separately preregistered feature and instruction ablation only with real isolated Agent execution and telemetry. Mark missing capability blocked.
6. Use independent Dot retesting and authorized private EPUB fixtures. Require no newly introduced serious defects, no source changes and no regression in supported features before release.

No test, benchmark, independent Agent trial or CI dispatch is recorded as executed for this review branch.
