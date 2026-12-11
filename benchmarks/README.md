# Benchmarks

Run benchmarks when changing performance-sensitive code. Live Agent guidance, token and ablation experiments are paused until the user explicitly resumes them in an authorized local environment. Normal development runs the deterministic regression suite, not every profile or external sample. Real-book compatibility is evaluated by the user and agent against their actual publications.

| Workload | Script |
| --- | --- |
| Query, CLI and validated publication | `profile.py` |
| Guarded bulk native edits | `native_edits.py` |
| Draft split and merge | `draft_structure.py` |
| Paired CLI/API startup, schema and query profiling | `cli_profile.py` |
| Optional real publication analysis | `real_book.py` |
| [Agent guidance experiments](agent-ablation.md) | `agent_ablation.py` |
| [Specialized query experiments](feature-ablation.md) | `feature_ablation.py` |

See [P1–P3 acceptance](p2-acceptance.md) for the bundled reference library, supplemental grading and measurement gates.

## Running

Use the project-local development environment and a verified EPUBCheck version. Choose fresh profile paths.

```sh
.venv/bin/python -m memray run -o /tmp/epubkit-profile.bin benchmarks/profile.py
.venv/bin/python -m memray stats /tmp/epubkit-profile.bin
.venv/bin/python -m benchmarks.native_edits draft --chapters 1 --edits 100 --paragraphs 10000
.venv/bin/python -m benchmarks.native_edits epub --chapters 50 --edits 10 --paragraphs 10000
.venv/bin/python benchmarks/real_book.py /path/to/book.epub
```

For native edit profiles, use both one-resource and multi-resource workloads in each mode; add `--edit-allocations /path/to/fresh.bin` for edit-only allocation capture. Use `benchmarks/cli_profile.py compare BASELINE_SRC CURRENT_SRC OUTPUT_DIR` for paired CLI/API comparisons. The cloud verification workflow runs static and regression checks on normal changes; manual dispatch also runs the synthetic and CLI profiles. The [public EPUB matrix](https://github.com/LINYICo/EPUBKit/actions/workflows/real-books.yml) is manual and optional.

## Measurement rules

Pin the baseline and candidate, dependencies, interpreter, validator, workload and fixture hashes. Alternate runs on the same machine, record raw timings, medians, ranges and memory, and verify equivalent output and unchanged inputs. Full-process Memray allocations include imports and fixture setup but exclude the external JVM; separate uninstrumented timing from allocation captures. Do not interpret cumulative allocation as peak memory.

Real-book reports distinguish strict validation, approved baseline exceptions, safe rejections and skipped edits. Respect licenses and keep private publications local. Payload bytes and logical query counts do not establish actual Agent tokens or task success; evaluate those with isolated trials and verified telemetry.

Historical measurements and acceptance results are available in [Git history](https://github.com/LINYICo/EPUBKit/blob/bb7ce335df4eff53653ded373ff251a762cfc4d59715d9d13a803566f6de422b/benchmarks/README.md). Specialized query and instruction experiments retain their evidence and protocols in the linked documents.
