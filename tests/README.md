# Local verification

Run from the repository root with the [development environment](../references/environment.md) active. Verify a change before committing and pushing to GitHub.

```sh
uv lock --check
uv pip check
ruff format --check
ruff check
ty check
epubkit doctor --smoke
pytest -q --require-epubcheck --durations=10
git diff --check
```

The full suite requires the official stable EPUBCheck. For a fast iteration, use `pytest -q -m 'not epubcheck'`. A test can explicitly request `accept_candidate` to isolate an editor from publication. Tests marked `epubcheck` use the real validator. Work on temporary copies and verify rollback and source preservation.

| Area | Responsibility |
| --- | --- |
| [Core](core/) | Runtime probes, lazy loading, deterministic archive, URI and editing properties |
| [Contracts](contracts/) | Live operation discovery, JSON Schema and model agreement, pagination |
| [Editing](editing/) | Native document and resource operations, reference coverage and staged transactions |
| [Storage](storage/) | SQLite revision control, crash recovery, archive and filesystem guards |
| [Publication](publication/) | Creation, previews, migration fidelity, validator policy, packaged samples and exports |
| [Architecture](test_architecture.py) | Keep native editors independent of SQLite and application dispatch |
| [Guidance](test_documentation.py) | Check links, documented operations, resource limits and the domain index |

The sample test builds a wheel and source archive offline in a temporary directory and compares packaged files with the source library. See [sample provenance](../src/epubkit/samples/README.md) for optional local editions.

## Performance checks

Profile the same tests and inputs before and after a performance change. Use a fresh output directory for each run. The split and merge case exercises 50 chapters of 1,000 paragraphs and a separate forced disk fallback. Use the same command with the relevant tests for reference scanning, native edits or publication.

```sh
out=$(mktemp -d)
python -m profiling.tracing -o "$out/draft.pstats" -m pytest -q tests/storage/test_draft.py -k split_merge
python -c 'import pstats, sys; pstats.Stats(sys.argv[1]).strip_dirs().sort_stats("tottime").print_stats(15)' "$out/draft.pstats"
python -m memray run -o "$out/draft.bin" -m pytest -q tests/storage/test_draft.py -k split_merge
python -m memray stats "$out/draft.bin"
```

Compare peak memory, allocations and test durations under the same interpreter. Run private or full-length book checks only on explicit request. Keep books and reports outside Git.
