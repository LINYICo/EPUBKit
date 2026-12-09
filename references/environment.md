# Environment

macOS target. Reuse existing usable Homebrew tools. Obtain approval before installation or upgrades. If Homebrew is absent, use its official installation instructions only after approval.

Homebrew manages uv, EPUBCheck and its OpenJDK dependency:

    brew install uv epubcheck

From the project root:

    export UV_PYTHON_INSTALL_DIR="$PWD/.python"
    export UV_PYTHON_BIN_DIR="$PWD/.python-bin"
    export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
    export UV_CACHE_DIR="$PWD/.uv-cache"
    uv python install 3.15
    uv sync --python 3.15 --no-dev --upgrade
    .venv/bin/epubkit doctor --smoke

For an authorized refresh of an existing environment, run `brew update`, `brew upgrade uv epubcheck`, `uv python upgrade 3.15`, and `uv sync --python 3.15 --upgrade` with the project-local environment variables above. Check `uv --version`, `uv python list 3.15`, and `epubcheck --version`; a newly released CPython patch may not yet be available through uv. Keep the supported minimum at 3.15.2 until a higher minimum is actually required; verify the newest managed stable patch rather than silently treating an older installation as the latest.

For development, use uv sync --python 3.15 --upgrade and run .venv/bin/ruff check, .venv/bin/ruff format --check, .venv/bin/ty check, and .venv/bin/pytest. Local lock and environments are ignored. Do not silently fall back to an older incompatible release. Run commands using the verified environment instead of resolving dependencies on every call.

Doctor reports installed versions, import success, executable paths, Python compatibility and isolation. --smoke additionally builds and validates a temporary EPUB and checks Unicode search. Failure returns an ENV_NOT_READY JSON error; no dependency changes are performed. Dev packages are reported separately. Use the existing verified runtime until its environment changes. No latest-release network query is performed by doctor.

For performance investigations run `.venv/bin/python -m memray run -o /tmp/epubkit-profile.bin benchmarks/profile.py` and `.venv/bin/python -m memray stats /tmp/epubkit-profile.bin` (choose a new output file for each run). The synthetic workload reports archive size, median and inclusive p95 query latency across seven repetitions, and one validated edit duration. The allocation profile includes fixture generation and imports; it is not an isolated operation profile or evidence of real-book rendering performance. Compare identical workloads and environment versions before claiming improvement.

The first macOS ARM64 baseline (commit 9e6ca0a, CI 48058953921) recorded 1.943 GB cumulative allocations and 48.271 MB peak, with read_input allocating 1.680 GB. Inspect median/p95 2.22/3.81 ms; first-page content search 6.74/7.59 ms; reference scan 185.62/239.22 ms; one validated edit 6.95 s. This synthetic run includes fixture creation and imports, and excludes the external JVM's allocations. Subsequent comparisons must use the same workload; timing varies between runners.

See benchmarks/README.md for the measured before/after comparison and independent real-publication profile. Benchmark downloads are not part of normal EPUBKit execution. The optimized synthetic run (CI 48064468488) recorded 240.347 MB cumulative allocations and 15.073 MB peak; inspect and content tail latency did not uniformly improve.
