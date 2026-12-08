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
    .venv/bin/epubkit doctor

For development, use uv sync --upgrade and run .venv/bin/ruff check, .venv/bin/ruff format --check, .venv/bin/ty check, and .venv/bin/pytest. Local lock and environments are ignored. Do not silently fall back to an older incompatible release. Run commands using the verified environment instead of resolving dependencies on every call.
