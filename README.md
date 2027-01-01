# EPUBKit

EPUBKit gives your agent tools to inspect and edit existing EPUBs on macOS. Describe the change in your own words. The agent plans the work, and EPUBKit checks the source, writes EPUB 3.3, and validates the output with EPUBCheck.

## Feature

- **Inspect** EPUB 2 and 3 archives without extracting them: package metadata, spine, navigation, images, fonts and broken links.
- **Search** XHTML, CSS, SVG and NCX sources with exact UTF-8 byte offsets for precise edits.
- **Preview** metadata changes, typed markup repairs, resource moves, asset changes, TOC rebuilds and EPUB 2 upgrades in memory.
- **Guard** edits with source and resource SHA-256 digests, rejecting stale files and ambiguous batches before anything is written.
- **Save** a reviewed candidate only after the pinned EPUBCheck passes without warnings, always to a new destination.

## Install

Requires Apple Silicon, macOS 15 or later and Xcode Command Line Tools with Apple Clang 17 or later.

1. Clone the repository as `epubkit` in your agent’s skills directory, or extract the complete `epubkit/` folder from a release ZIP.
2. Use the Blood version pinned in [package.blood](package.blood). This checkout uses [Blood 0.0.30](https://github.com/anomalyco/blood/releases/tag/v0.0.30).
3. From the skill folder, run offline discovery. Expect `ok: true` and an `operations` list.

```sh
printf '%s\n' '{"operation":"tools"}' | blood --frozen run --offline
```

If locked packages are missing, run `blood pkg fetch` with approval, confirm [package.lock](package.lock) is unchanged and retry. Stop if the toolchain or lock file differs.

Saving also requires [EPUBCheck 5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) at `/opt/homebrew/bin/epubcheck`. Homebrew installs Java with `brew install epubcheck`.

## Usage

Ask your agent to start with a read-only check.

> Inspect `/books/novel.epub`. List broken navigation links with their source files and targets.

> Preview a fix for the first broken link. Show the old and new targets before saving anything.

Agents send one JSON request up to 128 KiB to `blood --frozen run --offline` over stdin and close the stream. Each response reports `ok`; failures include a stable error code and recovery hint.

```json
{
  "operation": "book.inspect",
  "source": "/books/novel.epub",
  "view": "full",
  "fingerprint_source": true
}
```

For broken navigation, check `documents[].links` where `kind` is `toc`. Report the document path, `href` and `status`. Use [inspection views](references/inspection.md#inspection-views) to narrow the response by path or issue.

Review the [preview and candidate summary](references/save.md#candidate-preparation) before authorizing a save to a new path. See the [operation guide](SKILL.md) and [limits](references/limits.md#limits).

## Development

Run from the repository root.

```sh
blood --frozen test --engine native
blood --frozen check
blood --frozen lint
```

Run the [stdin check](#install). The source checkout includes `AGENTS.md` and `DEVELOPMENT.md` for contributor and packaging instructions.

## License

[MIT](LICENSE)
