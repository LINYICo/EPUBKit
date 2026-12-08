# Environment

macOS target. Reuse existing usable Homebrew tools. Obtain approval before installation or upgrades. If Homebrew is absent, use its official installation instructions only after approval.

Homebrew manages uv, EPUBCheck and its OpenJDK dependency:

    brew install uv epubcheck

From the project root:

    export UV_PYTHON_INSTALL_DIR="$PWD/.python"
    export UV_PYTHON_BIN_DIR="$PWD/.python-bin"
    export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
    export UV_CACHE_DIR="$PWD/.uv-cache"
    uv python install
    uv sync --no-dev --upgrade
    .venv/bin/epubkit doctor --smoke

For development, use uv sync --upgrade and run .venv/bin/ruff check, .venv/bin/ruff format --check, .venv/bin/ty check, and .venv/bin/pytest. Local lock and environments are ignored. Do not silently fall back to an older incompatible release. Run commands using the verified environment instead of resolving dependencies on every call.

Doctor reports installed versions, import success, executable paths, Python compatibility and isolation. --smoke additionally builds and validates a temporary EPUB and checks Unicode search. Failure returns an ENV_NOT_READY JSON error; no dependency changes are performed. Dev packages are reported separately. Use the existing verified runtime until its environment changes. No latest-release network query is performed by doctor.

For performance investigations run `.venv/bin/python -m memray run -o /tmp/epubkit-profile.bin benchmarks/profile.py` and `.venv/bin/python -m memray stats /tmp/epubkit-profile.bin` (choose a new output file for each run). The synthetic workload reports archive size, median and inclusive p95 query latency across seven repetitions, and one validated edit duration. The allocation profile includes fixture generation and imports; it is not an isolated operation profile or evidence of real-book rendering performance. Compare identical workloads and environment versions before claiming improvement.
