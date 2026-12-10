# Performance and compatibility benchmarks

## Synthetic baseline

Run in the verified environment:

    .venv/bin/python -m memray run -o /tmp/epubkit-profile.bin benchmarks/profile.py
    .venv/bin/python -m memray stats /tmp/epubkit-profile.bin

Use a fresh output path. Workload: 50 chapters, 1,001 paragraphs per chapter, highly compressible synthetic text, seven repetitions per query, one validated metadata edit. The profile includes imports and fixture generation. The first-page content query is not a full text scan. Memray allocation peaks exclude the external JVM; timings vary by runner.

| Metric | Baseline | Optimized |
| --- | ---: | ---: |
| Cumulative allocations | 1,943 MB | 240.347 MB |
| Peak allocated memory | 48.271 MB | 15.073 MB |
| Largest allocation | 33.554 MB | 1.049 MB |
| Inspect median / p95 | 2.22 / 3.81 ms | 3.75 / 4.16 ms |
| Content median / p95 | 6.74 / 7.59 ms | 4.11 / 12.94 ms |
| References median / p95 | 185.62 / 239.22 ms | 122.99 / 158.56 ms |
| One validated edit | 6.95 s | 3.29 s |

Baseline: [CI 48058953921](https://github.com/LINYICo/EPUBKit/actions/runs/48058953921), commit 9e6ca0a. Optimized: [CI 48064468488](https://github.com/LINYICo/EPUBKit/actions/runs/48064468488), commit 6e6abc5. Both used macOS ARM64, Python 3.15.2 and Memray 1.21.0. Cumulative allocations fell approximately 87.6% and peak allocations 68.8%. Separate runner timings are observational, not controlled causal estimates; content p95 and inspect median increased.

## Real publications

The independent Real EPUB benchmarks workflow downloads five public samples from Project Gutenberg and the EPUB 3 Samples Project, without committing the books. The first two Gutenberg samples are:

- [eBook 10](https://www.gutenberg.org/ebooks/10): long text, EPUB 3.
- [eBook 56588](https://www.gutenberg.org/ebooks/56588): illustrated book, approximately 13.3 MB according to the source catalog.

For an existing local EPUB:

    .venv/bin/python -m memray run -o /tmp/real-book.bin benchmarks/real_book.py /path/to/book.epub
    .venv/bin/python -m memray stats /tmp/real-book.bin

The JSON report includes actual SHA-256, archive and expanded size, entry count, OPF version, median/p95 query timings, static coverage issues, baseline EPUBCheck acceptance, conditional metadata edit and process peak RSS. An invalid, protected or ambiguous-title source skips editing. Unsupported operations are recorded as failures; a successful benchmark process alone does not mean every operation succeeded. A top-level profile failure exits nonzero. The workflow runs on changes to source code, benchmarks, tests or dependencies. Source files are preserved. Downloads may change, so compare matching hashes and versions. Do not redistribute books or modified copies without checking applicable rights.

First real-book run: [CI 48066490160](https://github.com/LINYICo/EPUBKit/actions/runs/48066490160). Both samples completed inspection, content and navigation queries and preserved the original bytes. Bible: 1.717 MB archive, 79 members, reference scan median 122.57 ms, Memray peak 11.805 MB. Illustrated: 13.935 MB, 711 members, reference scan median 466.99 ms, Memray peak 13.898 MB. Both triggered a conservative CSS attribute selector coverage issue and failed original EPUBCheck; edits were skipped. These are read-only performance results, not successful real-book edit validation. Subsequent runs report example baseline errors.

The matrix also includes Moby Dick and Children's Literature from the [EPUB 3 Samples Project release 20230704](https://github.com/IDPF/epub3-samples/releases/tag/20230704), licensed under CC-BY-SA 3.0 unless specified otherwise. Test copies are temporary and not redistributed. The benchmark now explicitly exercises the baseline exception on invalid, unprotected sources with an unambiguous title; output reports published, validated and baseline_exception separately. A published baseline exception is not full conformance. Source hashes are checked after every run.

Independent Linux acceptance at 996931d (Python 3.15.2, EPUBCheck 5.4.0): 191/191 project tests; 38 independent PASS and 30 SAFE_REJECT, one format-only failure, one platform block, three skipped. 27 real publications preserved their original hashes; 22 metadata edits published (7 strictly validated, 15 baseline exceptions). Four-operation synthetic batch P50 17.780 s versus 83.535 s for separate edits (4.70x, 3 paired repetitions). The later EPUB 3.3-only policy changes legacy input behavior; do not assume these older compatibility outcomes still apply. The Linux benchmark reported XML parsing as the largest allocation source (125.24 MB of cumulative allocations in the synthetic run), and CLI help P50 965.85 ms. Parser reuse and deferred CLI imports require new measurements; the synthetic benchmark now records CLI startup separately. No private books, source text, or private sample hashes are committed.

The real-book matrix includes Gutenberg #84 EPUB 2 specifically to exercise the new strict EPUB 3.3 migration target. Source inspection retains the actual OPF version. An EPUB 2 candidate must fully validate after migration; previous-version error exemptions are not carried across standards.

## Post-refactor public sample acceptance

[Real EPUB benchmarks 48307213168](https://github.com/LINYICo/EPUBKit/actions/runs/48307213168), commit 03252eb: all five samples completed their profiles and retained their original SHA-256. All ten recorded query scenarios completed for every sample; static coverage diagnostics remain visible.

| Sample | Original OPF | Metadata edit | Strict migration |
| --- | --- | --- | --- |
| Bible | 3.0 | Baseline exception | Not applicable |
| Illustrated | 3.0 | Baseline exception | Not applicable |
| Frankenstein | 2.0 | Strictly validated | Strictly validated, OPF 3.0 |
| Moby Dick | 3.0 | Strictly validated | Not applicable |
| Children's Literature | 3.0 | Skipped by protection/title precondition | Not applicable |

These are historical results from that commit, not acceptance of all 27 prior samples. Five private legacy books require an authorized local environment; no private books or their hashes are uploaded.

## Second optimization round

[Cloud verification 48082071744](https://github.com/LINYICo/EPUBKit/actions/runs/48082071744) compared baseline 996931d and current f3f951c on the same Linux runner, using the same updated synthetic script, environment and seven repetitions per query/startup. Both edits validated. CLI help median/p95 252.31/447.10 ms to 133.20/139.17 ms; reference median/p95 163.59/182.17 ms to 161.58/176.91 ms; cumulative allocations 639.552 to 408.823 MB; peak allocations 18.833 to 15.240 MB. XML parse allocations were 125.241 and 124.250 MB. The large import allocation difference also reflects the baseline worktree's module initialization and cache state; it is not solely attributable to parser reuse. The benchmark runs baseline first and excludes child-process heap usage. These figures do not substitute for macOS or real-book validation.

## Draft structural snapshots

`benchmarks/draft_structure.py` measures five split/merge pairs on a 50-chapter SQLite workspace. It excludes fixture setup and digest queries from elapsed operation timings; Memray includes the entire process. The cloud performance job compares stage 4 (`f29bc1b`) with the current source on the same runner using this script and environment. It reports median timings, individual timings, database size, and memory allocations. The fixture is synthetic, not a real imported publication. A separate real EPUB matrix continues to validate existing-book behavior. Results must be reviewed before claiming a speedup.

Public real-book benchmarking is temporarily manual-only. Use the Real EPUB benchmarks workflow's manual dispatch when authorized. The synthetic performance job remains automatic. At `77a38c1`, the draft benchmark measured split 308.33 to 284.43 ms, merge 306.83 to 283.16 ms, cumulative allocation 2.032 to 1.074 GB, and peak allocation 23.574 to 23.836 MB ([same-runner CI](https://github.com/LINYICo/EPUBKit/actions/runs/48458609140)). These measurements cover synthetic drafts only.
