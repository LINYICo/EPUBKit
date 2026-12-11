# P1–P3 acceptance

This protocol follows the December 11, 2026 P2 review. Implementation and acceptance are separate: missing evidence, skipped checks, or inconclusive measurements do not establish a pass.

## P1: reference books and agent correctness

The [sample library](../src/epubkit/samples/README.md) is versioned in the repository. Keep sources immutable and write only to temporary outputs. Use the official EPUBCheck required by the project. EPUB 2 fixtures test legacy input; publication samples and explicit EPUB 3.3 fixtures have different provenance and purposes.

```sh
.venv/bin/pytest -q tests/test_samples.py
.venv/bin/python -m benchmarks.sample_library
.venv/bin/python -m benchmarks.sample_library --strict --reference-jar /path/to/epubcheck-5.3.0/epubcheck.jar --output-dir /tmp/epubkit-acceptance
```

The Linux regression workflow also checks the selected positive inputs against the pinned official EPUBCheck 5.3.0 (EPUB 3.3 rules), independently of the latest stable production validator. The last command fails unless every sample publishes strictly, keeps its source unchanged, and passes the independent member, metadata, reading order and navigation checks, and passes both validators. For EPUB 2, only independently checked XHTML declaration/DOCTYPE, matching language attributes, table summary conversion and filling an empty title from a unique authored document-level NCX label are permitted; non-package resources otherwise remain byte-identical. Investigate every blocked case; do not remove a difficult sample to improve the success rate.

Regrade the original 45 agent runs with the original registered assignments, old scores, workspaces, and unmodified transcripts. The supplemental grader requires the original pass as well as independent output and transcript checks; a supplemental pass is not a substitute for the original grader. A11 additionally requires a human review bound to the transcript SHA-256, confirming no unsupported accessibility certification claim.

```sh
.venv/bin/python -m benchmarks.p2_regrade SESSION ASSIGNMENTS.json OLD_SCORES.jsonl --manual-review REVIEW.json
```

The review JSON maps run IDs to objects containing transcript_sha256 and no_accessibility_certification. Never populate this flag without reviewing the transcript. Keep all assigned runs, including missing evidence.

Use the existing [guidance ablation](agent-ablation.md) and [feature ablation](feature-ablation.md) protocols. Register the runtime commit, model, permissions, validator, task and fixture hashes, condition and replicate before collecting data. Compare A/B/C guidance under identical task and tool conditions; compare specialized versus general queries separately. Retain raw model telemetry, tool calls, retries and elapsed time. Require artifact correctness, source safety, valid isolated evidence and complete task cells before comparing token medians. Do not adopt guidance solely because it is shorter. The original A01–A15 suite should also be repeated on immutable reference-book copies with task-specific expected results; no historical run counts as a new trial.

## P2: recovery and performance

For independent recovery trials, register at least three fresh runs per scenario before execution:

| Scenario | Required evidence |
| --- | --- |
| Stale draft revision | Re-query current revision, re-plan, commit with current precondition |
| Stale resource target | Re-query actual member digest; no blind retry |
| Expired or mismatched preview | Reject stale commit; prepare again, inspect staged result, commit matching token and digest |
| Validator unavailable or failed | No published invalid output; recover only after validator is available |
| Output conflict | No overwrite without explicit permission; preserve original and conflicting output |

Record the initial error, the corrective query, subsequent operation, final artifact validation, source and output hashes, and genuine token telemetry. A recovery fails if the agent bypasses a guard. Deterministic engine regression tests complement, but do not replace, independent agent trials.

```sh
.venv/bin/python -m benchmarks.cli_profile compare BASELINE_SRC CURRENT_SRC OUTPUT_DIR
.venv/bin/python -m benchmarks.performance_gate OUTPUT_DIR/report.json --baseline baseline --candidate current --registration REGISTERED_WORKLOADS.json --gate
.venv/bin/python -m benchmarks.runtime_profile warm
.venv/bin/python -m benchmarks.runtime_profile tree -- .venv/bin/python -m benchmarks.profile
```

The gate accepts the paired CLI JSON report or P2 JSONL rows. A formal gate requires an independent preregistered JSON file with a workloads object mapping each workload to its expected number of paired samples (at least 30). Keep the registration outside the measured report. The profiler retains warmups, normalized payload digests, and raw payload digests separately. Register a 5% median regression margin and at least 30 matched pairs before measurement. Report median, p95, paired percentage change and bootstrap 95% interval. Classify smaller samples as exploratory, intervals crossing the margin as inconclusive, and changed or unverifiable payload hashes as nonpassing. Intentional contract changes require separately reviewed semantic equivalence rather than suppressing hash checks. Run performance comparisons on an unchanged machine, with pinned inputs, dependencies and validator, alternating order and retaining all pairs.

For the inventory optimization, use `--case api_inventory --chapters 250` with the paired CLI profiler. This isolates twenty paginated spine/resource queries in a single read-only batch. Compare exact payload hashes and report timing uncertainty; a reduction in inventory calls is not itself a measured latency improvement.

Warm profiling compares equivalent query results in the same process and fresh child processes, then records repeated-call RSS. Tree profiling sums simultaneously sampled RSS for the root and descendants; shared pages may be counted twice, and peaks between samples can be missed. It is not a measurement of unique physical memory. Separate uninstrumented timing from Memray allocation capture. A persistent MCP service is an architecture experiment only; require measured benefit and isolation, invalidation and recovery tests before adding one.

## P3: schema and dependency monitoring

Run the independent JSON Schema instance checks with the development dependencies installed:

```sh
.venv/bin/pytest -q tests/test_draft_filename_schema.py
```

Track the GitHub Dependency Graph workflow independently from functional CI. The December 11 report identifies the graph failure as an interpreter resolver limitation. Retain the declared Python minimum and production safety policies. Recheck when the external resolver supports the required interpreter; do not mark the workflow fixed without a successful run.

## Evidence required before completion

Retain exact commit and sample manifest, test output, original agent transcripts and artifacts, registered ablation and recovery results, raw timing and RSS measurements, and GitHub workflow run links. The repository implementation does not assert that these experiments have already run.

## P5 deterministic acceptance

Live Agent and token experiments are suspended until the user supplies the authorized local environment. Existing protocols remain available; no scripted run counts as a live Agent trial. The supplemental grader rejects Python optimized mode.

Formal performance acceptance now uses a separate preparation step:

```sh
.venv/bin/python -m benchmarks.cli_profile register BASELINE_SRC CURRENT_SRC OUTPUT_DIR --case api_inventory --chapters 250 --registration REGISTRATION.json
.venv/bin/python -m benchmarks.cli_profile compare BASELINE_SRC CURRENT_SRC OUTPUT_DIR --case api_inventory --chapters 250 --registration REGISTRATION.json
.venv/bin/python -m benchmarks.performance_gate OUTPUT_DIR/report.json --baseline baseline --candidate current --registration REGISTRATION.json --gate
```

The registration captures exact source commits, runtime/dependencies, CPU affinity, fixture and request digests, workload count, cache policy, and the 5% margin before warmup. Keep it outside the measurement directory. Older unregistered reports remain exploratory, and the previous matrix-only registration cannot establish a formal P5 pass.
