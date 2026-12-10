# Benchmarks

Benchmarks measure execution time, allocation and compatibility. Results are commit-specific and do not establish reader rendering or universal performance.

## Agent instruction ablation

See the [preregistered protocol](agent-ablation.md) and provider-neutral preparation/grading harness. Unlike the Python payload benchmark, it requires actual isolated Agent runs and transcript/token telemetry. Fixture tests do not constitute an Agent outcome.

## Workloads

| Script | Workload |
| --- | --- |
| `profile.py` | 50 chapters × 1,001 paragraphs, seven query/startup repetitions, one validated metadata edit |
| `native_edits.py` | Same-resource or multi-resource guarded text batches; native EPUB publication and SQLite revision updates |
| `draft_structure.py` | 50-chapter SQLite draft, five split/merge pairs |
| `cli_profile.py` | Paired cold-process CLI and fresh-process API phases: 20 alternating baseline/current pairs per workload on a dedicated Linux CI job |
| `real_book.py` | One existing EPUB: inspection, bounded query scenarios, Agent query costs, validation and conditional editing |

Run from the project root in a verified development environment when authorized:

```sh
.venv/bin/python -m memray run -o /tmp/epubkit-profile.bin benchmarks/profile.py
.venv/bin/python -m memray stats /tmp/epubkit-profile.bin
.venv/bin/python -m memray run -o /tmp/epubkit-draft.bin benchmarks/draft_structure.py
.venv/bin/python -m memray stats /tmp/epubkit-draft.bin
.venv/bin/python benchmarks/real_book.py /path/to/book.epub
```

Choose fresh profile paths. Memray includes imports and fixture setup, excludes external JVM allocations; draft operation timings exclude setup and digest queries. Compare identical workloads, resolved versions and sample hashes. CI follows the latest stable EPUBCheck; record the actual version and compare paired workloads under the same environment. Historical results remain version-specific. Local development tests are currently deferred.

## Native edit profiling

After approval, compare the review branch against `3b1ceb5` with identical dependencies and fixtures. Use `python -m benchmarks.native_edits draft --chapters 1 --edits 100 --paragraphs 10000` for repeated edits of one resource and `python -m benchmarks.native_edits epub --chapters 50 --edits 10 --paragraphs 10000` for many resources; run both modes on both workload shapes. Each run verifies edited text and original fixture hashes. EPUB timing includes strict EPUBCheck; Draft timing measures one committed revision. Compare like modes only. Repeat in alternating order on the same runner; collect actual wall and CPU times, and separately profile with `python -m memray run -m benchmarks.native_edits`. Memray includes setup and verification, and excludes JVM allocations. No result or memory improvement is asserted before execution. Use the existing CLI and structural benchmarks to isolate schema, query and snapshot costs.

Pass `--edit-allocations /path/to/fresh.bin` to `benchmarks.native_edits` for a separate capture restricted to the edit and publication call. Fixture construction, query planning, result queries and source checks are outside that capture. Use the same capture scope for both versions.

See [feature ablation](feature-ablation.md) for the separate Agent experiments.

## CLI regression profiling

The dedicated `cli-profile` CI matrix job compares the tested pre-refactor commit `0f28c06` with the checked-out version, using the same interpreter, dependencies and generated 50-chapter EPUB and SQLite draft. Every case warms up both versions once, then runs 20 sequential pairs with alternating order on one allowed CPU. Fresh processes measure wall and child CPU time; API workers separately measure model imports, dispatch imports, request reading/parsing, query or schema execution and serialization, plus process peak RSS. No cold filesystem-cache claim is made. Query results must agree (the documented explicit empty diagnostics in draft responses are normalized); schema payloads may differ by design. Input hashes and per-version output stability are checked. Raw pairs, environment, medians, ranges and paired percentage changes are logged; no timings are discarded.

Memray separately profiles fresh CLI processes for exact schema, Draft native query and ordinary query; allocation tracing is excluded from the uninstrumented timing samples. Hosted runner hardware is shared outside the job, so distinguish consistent CPU regressions from wall-clock noise. The benchmark is diagnostic, not a fixed timing threshold or an Agent token measurement. It uses synthetic fixtures; existing real-book and publication benchmarks remain authoritative for those separate workloads.

## Synthetic results

Same Linux runner, [CI 48458609140](https://github.com/LINYICo/EPUBKit/actions/runs/48458609140). General workload compares `996931d` with `77a38c1`; both edits validated.

| Metric | Baseline | Current |
| --- | ---: | ---: |
| CLI help median | 195.34 ms | 107.13 ms |
| Inspect median | 0.95 ms | 0.95 ms |
| First-page content median | 3.50 ms | 3.32 ms |
| Deep-page content median | 132.16 ms | 106.66 ms |
| Absent text median | 134.12 ms | 118.17 ms |
| References median | 104.72 ms | 104.38 ms |
| Validated edit | 4.44 s | 3.53 s |
| Cumulative allocations | 1.003 GB | 801.550 MB |
| Peak allocations | 18.865 MB | 16.755 MB |

The draft workload compares `f29bc1b` with `77a38c1`.

| Metric | Baseline | Current |
| --- | ---: | ---: |
| Split median | 308.33 ms | 284.43 ms |
| Merge median | 306.83 ms | 283.16 ms |
| Cumulative allocations | 2.032 GB | 1.074 GB |
| Peak allocations | 23.574 MB | 23.836 MB |

Both draft runs finish at 50 chapters, revision 11 and 1,916,928 database bytes. The optimized path removes temporary ZIP builds for normal structural edits at a small peak-allocation cost. Baseline runs first; timing differences are observational.

## Real EPUB matrix

The [workflow](https://github.com/LINYICo/EPUBKit/actions/workflows/real-books.yml) runs automatically on relevant main-branch changes and supports manual dispatch. It downloads public samples without committing them.

| Sample | Source |
| --- | --- |
| Bible | [Gutenberg 10](https://www.gutenberg.org/ebooks/10) |
| Illustrated | [Gutenberg 56588](https://www.gutenberg.org/ebooks/56588) |
| Frankenstein, EPUB 2 | [Gutenberg 84](https://www.gutenberg.org/ebooks/84) |
| Moby Dick | [EPUB 3 Samples](https://github.com/IDPF/epub3-samples/releases/tag/20230704) |
| Children's Literature | [EPUB 3 Samples](https://github.com/IDPF/epub3-samples/releases/tag/20230704) |
| Kusamakura (Japanese vertical writing) | [EPUB 3 Samples](https://github.com/IDPF/epub3-samples/releases/tag/20230704) |
| Haruko (fixed layout) | [EPUB 3 Samples](https://github.com/IDPF/epub3-samples/releases/tag/20230704) |
| Linear Algebra (MathML) | [EPUB 3 Samples](https://github.com/IDPF/epub3-samples/releases/tag/20230704) |
| Moby Dick (media overlays) | [EPUB 3 Samples](https://github.com/IDPF/epub3-samples/releases/tag/20230704) |

Reports include source hash, archive size, OPF version, query medians/p95, coverage issues, validation, conditional edit outcomes and peak RSS. The Agent query workload compares five separate logical queries with one compact batch, checks projected result equivalence, and reports normalized UTF-8 JSON bytes, exact versus category schema bytes and in-process elapsed times. These are payload and logical-call measurements, not model token counts, subprocess timings or end-to-end Agent task success. A completed profile does not imply every operation succeeded. Distinguish strict validation, authorized existing-error exceptions, safe rejections and skipped edits. Preserve sample licenses; never upload private books without authorization.

The real-book workflow passes the matrix ID with `--sample-id`. The Bible stylesheet relocation checks target references, stylesheet bytes and unrelated members, and can use the same eligible existing-error exception as the metadata edit. The Japanese vertical and MathML samples check that incomplete static coverage rejects stylesheet relocation and leaves the output absent. An unexpected edit outcome fails the job. Metadata reports label multiple titles, missing titles and protected input separately.

At `03252eb`, [public sample CI](https://github.com/LINYICo/EPUBKit/actions/runs/48307213168) preserved all five original hashes: Frankenstein and Moby Dick strictly validated edits, Bible and Illustrated retained baseline errors, and Children's Literature skipped editing. These are historical outcomes. All five jobs passed at `77a38c1` ([CI](https://github.com/LINYICo/EPUBKit/actions/runs/48458609194)) and `51b7622` ([CI](https://github.com/LINYICo/EPUBKit/actions/runs/48461905528)); do not infer all strict edits passed.

## Test efficiency

| Linux CI | Test executions | Total test execution time across jobs |
| --- | ---: | ---: |
| `77a38c1` | 774 (441 unique cases) | 992.57 s |
| `93ea021` | 441 | 288.56 s |

The full suite alone took 446.76 s before and 288.56 s after. Removing repeated cases eliminates 333 executions; the timing comparison is across separate CI runs. See [optimized CI](https://github.com/LINYICo/EPUBKit/actions/runs/48460990851). Independent delivery acceptance requires real-book task and reader verification.

Earlier measurements remain in Git history.

At `b17f273`, [Linux](https://github.com/LINYICo/EPUBKit/actions/runs/48472965169), [macOS](https://github.com/LINYICo/EPUBKit/actions/runs/48472964377) and [public EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48472964312) passed with Python 3.15.3 and EPUBCheck 5.4.0. The previous independent acceptance of 28 books remains historical (308 PASS, 66 SAFE_REJECT, 2 BASELINE_EXCEPTION, 3 FAIL, 16 other of 395 checks at `1cd51bf`); revalidation is required before a delivery claim.
