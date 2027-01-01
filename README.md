# EPUBKit

EPUBKit gives your agent tools to inspect and edit existing EPUBs on macOS. Describe the change in your own words. The agent plans the work, and EPUBKit checks the source, writes EPUB 3.3, and validates the output with EPUBCheck.

## Feature

- **Inspect** EPUB 2 and 3 archives without extracting them: package metadata, spine, navigation, images, fonts and broken links.
- **Search** XHTML, CSS, SVG and NCX sources with exact UTF-8 byte offsets for precise edits.
- **Preview** metadata changes, typed markup repairs, resource moves, asset changes, TOC rebuilds and EPUB 2 upgrades in memory.
- **Format** XHTML and CSS, including media queries, with guarded byte-range edits.
- **Organize** contributors and subjects, preserve role references and align cover declarations for Finder.
- **Compare** [two revisions](references/inspection.md#compare-archives) by body text, images, stylesheets, navigation and reading order.
- **Guard** edits with source and resource SHA-256 digests, rejecting stale files and ambiguous batches before anything is written.
- **Save** a reviewed candidate only after the pinned EPUBCheck passes without warnings, always to a new destination.

## Install

EPUBKit supports Apple Silicon (M1 and newer). We recommend macOS 27+ and the latest Xcode. Build on the Mac that runs the skill.

1. Clone the repository as `epubkit` in your agent’s skills directory, or extract the complete `epubkit/` folder from a release ZIP.
2. Use [Blood 0.0.30](https://github.com/anomalyco/blood/releases/tag/v0.0.30) with the [locked packages](package.lock).
3. From the skill folder, run offline discovery. Expect `ok: true` and an `operations` list.

```sh
printf '%s\n' '{"operation":"tools"}' | BLOOD_CPU=native blood --frozen run --offline --release
```

If locked packages are missing, ask before running `blood pkg fetch` and confirm `package.lock` is unchanged.

Saving requires [EPUBCheck 5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) at `/opt/homebrew/bin/epubcheck` with a working Java runtime.

## Usage

Ask your agent to start with a read-only check.

> Inspect `/books/novel.epub`. List broken navigation links with their source files and targets.

> Preview a fix for the first broken link. Show the old and new targets before saving anything.

Each invocation reads one JSON request (up to 128 KiB) from stdin. Close stdin to receive the response. Failures include an error code and a recovery hint.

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
BLOOD_CPU=native blood --frozen test --engine native
blood --frozen check
blood --frozen lint
```

Run the [stdin check](#install). The source checkout includes `AGENTS.md` and `DEVELOPMENT.md` for contributor and packaging instructions.

## License

[MIT](LICENSE)
