# EPUBKit

An agent-first EPUB processing toolkit for macOS. The Agent decides what to change; the Python engine provides precise queries, explicit atomic operations, precondition checks and EPUBCheck validation.

## Features

- Inspect metadata, reading order, navigation, text, styles, fonts, resources and static references through targeted or batched queries.
- Edit XHTML, metadata, chapters, navigation, covers, CSS and assets with explicit operations and digest-bound preconditions.
- Inspect, subset, convert and embed licensed fonts; convert and remove assets explicitly.
- Create reflowable and fixed-layout EPUBs from TXT, JSON, HTML and XHTML.
- Maintain persistent SQLite drafts with revision-bound editing, history, checkpoints, backup and recovery.
- Export text, structured data, HTML, XHTML and native asset bundles.
- Preview changes, validate publications and publish atomically while preserving originals by default.

EPUB 3.3 is the write target. Supported EPUB 2 inputs can be migrated.

## Install

Requires macOS, Homebrew, Python 3.15.3 or later, uv and the latest stable EPUBCheck (at least 5.4.0).

```sh
git clone https://github.com/LINYICo/EPUBKit.git
cd EPUBKit
brew install uv openjdk epubcheck
export PATH="$(brew --prefix openjdk)/bin:$PATH"

export UV_PYTHON_INSTALL_DIR="$PWD/.python"
export UV_PYTHON_BIN_DIR="$PWD/.python-bin"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
export UV_CACHE_DIR="$PWD/.uv-cache"

uv python install 3.15.3 || UV_PYTHON_DOWNLOADS_JSON_URL="$PWD/.github/python-downloads.json" uv python install 3.15.3
uv sync --python 3.15.3 --no-dev --upgrade
.venv/bin/epubkit doctor --smoke
```

See the [environment guide](references/environment.md) for toolchain requirements and updates.

## Usage

```sh
.venv/bin/epubkit tools
.venv/bin/epubkit tools --schema --operation content.replace_text
.venv/bin/epubkit inspect book.epub --digest
.venv/bin/epubkit query request.json --compact
.venv/bin/epubkit execute plan.json
.venv/bin/epubkit validate output.epub
```

Give your Agent [SKILL.md](SKILL.md) as its workflow guide. Discover current operation schemas before constructing JSON requests and consult the [tool reference](references/tools.md) for shared conventions.

## How it works

The Agent inspects the publication, determines editorial intent, obtains exact preconditions and constructs an ordered operation plan. The engine checks those preconditions, stages changes to native ZIP, XML and CSS resources, and returns structured results. High-risk changes can be prepared for review before publication.

Existing EPUBs use native transactions; new books can use [SQLite drafts](docs/SQLite.md) with revision-bound edits. Publication requires the official stable EPUBCheck validator, subject to the documented, explicitly approved baseline exception. Source overwrites require explicit authorization and the current source digest.

Static analysis describes authored facts and known references. Reader appearance, computed styles, typography and font licensing require separate judgment. Unsupported structures, incomplete reference coverage, DRM and signatures may block edits.

See the [architecture](docs/ARCHITECTURE.md) and [transaction guide](references/transactions.md) for implementation details.

## Development

Develop directly on `main`. In the project-local environment, install development dependencies and run:

```sh
uv sync --python 3.15.3 --upgrade
uv build
.venv/bin/ruff format --check
.venv/bin/ruff check
.venv/bin/ty check
.venv/bin/pytest -q --require-epubcheck --durations=15
```

GitHub Actions runs [macOS checks](https://github.com/LINYICo/EPUBKit/actions/workflows/check.yml), [Linux verification](https://github.com/LINYICo/EPUBKit/actions/workflows/cloud-verification.yml) and [real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/workflows/real-books.yml).

See [development rules](AGENTS.md), [benchmarks](benchmarks/README.md) and the [changelog](CHANGELOG.md).

## License

[MIT](LICENSE)
