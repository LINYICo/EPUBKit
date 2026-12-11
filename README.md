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

## Usage

### Agent

Give a terminal-capable Agent the path to this repository and ask it to load [SKILL.md](SKILL.md). If the Agent supports skills, register the EPUBKit directory as a skill using the Agent's own installation mechanism. Run EPUBKit from its project root with the installed environment, or provide the Agent the absolute path to `.venv/bin/epubkit`.

Example request:

> Use EPUBKit to inspect book.epub, correct the title and author, and save a validated copy as corrected.epub. Preserve the original. Show a preview before any high-risk changes.

The Agent discovers current operation schemas, queries the relevant resources, binds the required preconditions and executes the approved edits. It reports the resulting file, validation and any warnings.

### CLI

From the project root, activate the installed environment:

```sh
source .venv/bin/activate
epubkit doctor --smoke
epubkit --help
epubkit tools
epubkit inspect book.epub --digest
```

Query metadata using a JSON request:

```sh
cat > request.json <<'JSON'
{"source":"book.epub","kind":"metadata","include_digest":true}
JSON
epubkit query request.json --compact
```

Discover the exact contract for an edit:

```sh
epubkit tools --schema --operation metadata.replace
```

Save the following example as `plan.json`, replacing the source SHA-256 and expected title with the actual values returned by inspection and queries:

```json
{
  "source": "book.epub",
  "output": "corrected.epub",
  "source_sha256": "<actual source SHA-256>",
  "operations": [
    {
      "operation": "metadata.replace",
      "field": "title",
      "expected": "Original title",
      "value": "Corrected title"
    }
  ]
}
```

```sh
epubkit execute plan.json
epubkit validate corrected.epub
```

Use the live schemas for creation, export, previews and draft operations. The [tool reference](references/tools.md) explains request conventions, preconditions and error results.

## How it works

The Agent inspects the publication, determines editorial intent, obtains exact preconditions and constructs an ordered operation plan. The engine checks those preconditions, stages changes to native ZIP, XML and CSS resources, and returns structured results. High-risk changes can be prepared for review before publication.

Existing EPUBs use native transactions; new books can use [SQLite drafts](docs/SQLite.md) with revision-bound edits. Publication requires the official stable EPUBCheck validator, subject to the documented, explicitly approved baseline exception. Source overwrites require explicit authorization and the current source digest.

Static analysis describes authored facts and known references. Reader appearance, computed styles, typography and font licensing require separate judgment. Unsupported structures, incomplete reference coverage, DRM and signatures may block edits.

## Development

Work directly on `main`. Complete Install first and reuse its project-local environment. In a new shell, restore the environment variables from Install before running uv.

```sh
uv sync --python 3.15.3
source .venv/bin/activate
epubkit doctor --smoke
```

Format and check the code, run the full test suite with EPUBCheck, and build the distribution before committing:

```sh
ruff format
ruff format --check
ruff check
ty check
pytest -q --require-epubcheck --durations=15
uv build
```

Add regression tests for behavior changes, including invalid input, stale preconditions and rollback when applicable. For performance changes, compare the same workload and dependency versions using Memray. Review the diff before committing. Upgrade dependencies explicitly with `uv sync --python 3.15.3 --upgrade`.

## License

[MIT](LICENSE)
