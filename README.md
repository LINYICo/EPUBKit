# EPUBKit

A native, agent-first EPUB processing toolkit for macOS.

The initial development slice implements EPUB inspection and exact metadata add, replace and remove, declared raster cover replacement with transaction-based publication and official EPUBCheck validation. Additional planned functions are not yet implemented.

## Install

Read [environment setup](references/environment.md). Use project-local uv and the latest stable compatible Python and dependencies. Homebrew manages uv, EPUBCheck and OpenJDK.

## Usage

Read [SKILL.md](SKILL.md) and the [tool reference](references/tools.md).

    .venv/bin/epubkit doctor
    .venv/bin/epubkit inspect book.epub --digest
    .venv/bin/epubkit tools --schema

## Development

See [AGENTS.md](AGENTS.md). Run Ruff, ty, pytest and Hypothesis from the verified project environment. Use Memray for profiling. Tests exercise the first metadata slice, including real EPUBCheck validation on macOS CI.

## License

MIT.
