# EPUBKit

A native, agent-first EPUB processing toolkit for macOS.

The initial development slice implements EPUB inspection and exact metadata add, replace and remove, declared raster cover replacement, and scoped XHTML search and exact text replacement, manifest inventory, Spine reading order and NAV/NCX label editing, static reference inspection and guarded raster resource relocation with transaction-based publication and official EPUBCheck validation. Additional planned functions are not yet implemented.

## Install

Read [environment setup](references/environment.md). Use project-local uv and the latest stable compatible Python and dependencies. Homebrew manages uv, EPUBCheck and OpenJDK.

## Usage

Read [SKILL.md](SKILL.md) and the [tool reference](references/tools.md).

    .venv/bin/epubkit doctor
    .venv/bin/epubkit inspect book.epub --digest
    .venv/bin/epubkit tools --schema

## Development

See [AGENTS.md](AGENTS.md). Run Ruff, ty, pytest and Hypothesis from the verified project environment. Use Memray for profiling. Tests cover metadata and cover transactions, URI handling, input validation, source preservation and real EPUBCheck validation on macOS CI.

## License

MIT.

CSS tooling includes static selector queries and exact edits to existing external stylesheet declarations.

Font tooling includes single-face font inspection, character coverage and conservative opt-in subsetting.

Font replacement and EPUB 3 embedding support explicit font files, digest and permission checks, and optional webfont wrapper conversion.

New EPUB 3 publications can be built from ordered UTF-8 text and static XHTML chapters via the execute command.

Creation supports conservative static HTML conversion, explicitly imported raster images and CSS, and optional cover pages.

Chapter structure operations support insertion and guarded deletion in simple EPUB 3 publications.

Simple EPUB 3 chapters can also be split at a top-level body boundary or merged with the adjacent compatible chapter.

Conservative unused raster detection and explicit removal are available with static reference checks.

Agent owns content and resource cleanup choices within the authorized task; the Python engine applies explicit operations and validates publication.

Edit and creation requests support explicit transaction preparation, review, commit and abort through the existing execute command.

XHTML body subtree CRUD, external stylesheet rule/declaration CRUD, bounded resource byte queries and explicit image/CSS asset CRUD are available. Runtime doctor --smoke and a synthetic Memray profile are included in CI.
