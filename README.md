# EPUBKit

An agent-first EPUB processing toolkit for macOS. The agent makes editorial decisions, while the Python engine provides structured queries, explicit edit operations, precondition checks, atomic transactions and EPUBCheck validation.

## Features

- **Inspection:** Structured queries for metadata, reading order, navigation, content, styles, fonts and resource references.
- **Editing:** Explicit operations on XHTML, CSS, metadata, chapters, navigation, covers and publication resources.
- **Resources:** Image transformation, font inspection, replacement and embedding.
- **Creation:** Reflowable and fixed-layout EPUB creation from TXT, JSON, HTML and XHTML.
- **Drafts:** Revision-controlled SQLite workspaces with checkpoints, backup and recovery.
- **Export:** Text, JSON, HTML, XHTML and EPUB resource bundles.
- **Publication:** Transaction previews, digest-based preconditions, EPUBCheck validation and atomic output.

## Install

Requires macOS, Homebrew, Python 3.15.3 or later, uv 0.13.14 or later, the latest stable OpenJDK and the latest stable EPUBCheck (at least 5.4.0).

```sh
git clone https://github.com/LINYICo/EPUBKit.git
cd EPUBKit
brew install uv openjdk epubcheck
export PATH="$(brew --prefix openjdk)/bin:$PATH"

export UV_PYTHON_INSTALL_DIR="$PWD/.python"
export UV_PYTHON_BIN_DIR="$PWD/.python-bin"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
export UV_CACHE_DIR="$PWD/.uv-cache"

uv python install 3.15.3 || UV_PYTHON_DOWNLOADS_JSON_URL="$PWD/references/python-downloads.json" uv python install 3.15.3
uv sync --locked --python 3.15.3 --no-dev
.venv/bin/epubkit doctor --smoke
```

## Usage

### Agent

Give a terminal-capable agent this repository and load [SKILL.md](SKILL.md) using the agent's skill mechanism or directly as instructions. Run from the project root with the installed environment.

> Use EPUBKit to correct the title and author in book.epub and save a validated copy as corrected.epub. Preserve the original.

The agent discovers schemas, queries current facts, plans explicit changes and handles editorial decisions, compatibility issues and recovery with the available tools.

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

The agent inspects the publication, plans edits and binds current preconditions. The engine stages ordered changes to native ZIP, XML and CSS resources, then returns structured results. High-risk changes can be prepared for review.

Existing EPUBs use native transactions; new books can use [SQLite drafts](references/drafts.md) with revision-bound edits. Publication requires the official stable EPUBCheck validator, subject to the documented, explicitly approved baseline exception. Source overwrites require explicit authorization and the current source digest.

The agent handles typography, compatibility adaptations, accessibility evaluation and other editorial decisions. The engine exposes native facts and explicit edits, preserves ordinary external hyperlinks, and never fetches linked content. Incomplete reference coverage, unsupported structures, DRM and signatures may block unsafe edits.

## Reference publications

The [sample library](src/epubkit/samples/README.md) provides pinned EPUB 2 and EPUB 3 inputs for inspection, comparison and testing in both source and installed distributions. Locate it with `python -c 'from epubkit.samples import sample_root; print(sample_root())'`. Copy them before editing.

## Development

Develop and test locally on `main`. GitHub stores the synchronized repository. GitHub Actions is disabled. Restore the environment variables from Install in each new shell, then run the [local checks](tests/README.md).

```sh
uv sync --locked --python 3.15.3
source .venv/bin/activate
uv pip check
ruff format --check
ruff check
ty check
epubkit doctor --smoke
pytest -q --require-epubcheck
```

The suite builds and checks both distributions in a temporary directory. Review the diff before committing and pushing to GitHub. See [environment setup](references/environment.md) for dependency updates and offline builds.

## License

[MIT](LICENSE)
