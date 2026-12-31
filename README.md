# EPUBKit

EPUBKit is a [Blood](https://github.com/anomalyco/blood) skill that lets AI agents inspect, repair and validate EPUB books safely. Every change is previewed in memory against the original bytes, checked with EPUBCheck, and saved as a new EPUB 3.3 copy — the original is never touched.

## Feature

- **Inspect** EPUB 2 and 3 archives without extracting them: package metadata, spine, navigation, images, fonts and broken links.
- **Search** XHTML, CSS, SVG and NCX sources with exact UTF-8 byte offsets for precise edits.
- **Preview** metadata changes, typed markup repairs, resource moves, asset changes, TOC rebuilds and EPUB 2 upgrades in memory.
- **Guard** edits with source and resource SHA-256 digests, rejecting stale files and ambiguous batches before anything is written.
- **Save** a reviewed candidate only after the pinned EPUBCheck passes without warnings, always to a new destination.

## Install

Requires Apple Silicon, macOS 15 or later and Xcode Command Line Tools.

1. Clone the repository as `epubkit` in your agent’s skills directory, or extract the complete `epubkit/` folder from a release ZIP.
2. Use the Blood version pinned in [package.blood](package.blood). This checkout uses [Blood 0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28). Older releases may require a different version.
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

Check `ok`, then read `kind: "toc"` entries in `documents[].links` and report the document path, `href` and `status` for each broken target. Use `summary` for counts alone or `package` for metadata and digests.

The workflow is inspect → preview → prepare → save. Previews and candidate preparation stay in memory and grant no write permission; `candidate.save` validates the reviewed plan and writes to an unused path. See the [operation guide](SKILL.md), [inspection views](references/inspection.md#inspection-views), [save checks](references/save.md#save-a-new-file) and [limits](references/limits.md#limits).

## Development

Run from the repository root.

```sh
blood --frozen test --engine native
blood --frozen check
blood --frozen lint
```

Use the offline discovery command to exercise stdin. Contributor rules live in [AGENTS.md](AGENTS.md), source layout and release steps in [DEVELOPMENT.md](DEVELOPMENT.md).

## License

[MIT](LICENSE)
