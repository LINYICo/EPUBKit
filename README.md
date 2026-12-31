# EPUBKit

EPUBKit is a [Blood](https://github.com/anomalyco/blood) skill that gives AI agents a safe way to work with EPUB files. Inspect a book, preview repairs in memory, and save a validated EPUB 3.3 copy under a new name — the original stays untouched.

## Feature

- **Inspect** metadata, reading order, navigation, images, fonts and broken links.
- **Search** XHTML, CSS, SVG and NCX source with byte offsets for precise edits.
- **Preview** metadata changes, markup repairs, resource moves and EPUB 2 upgrades in memory.
- **Save** the reviewed bytes only after EPUBCheck passes without warnings.

## Install

Requires Apple Silicon, macOS 15 or later and Xcode Command Line Tools.

1. Clone the repository as `epubkit` in your agent’s skills directory, or extract the complete `epubkit/` folder from a release ZIP.
2. Use the Blood version pinned in that folder’s [package.blood](package.blood). This checkout uses [Blood 0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28). Older releases may require a different version.
3. From the skill folder, run offline discovery. Expect `ok: true` and an `operations` list.

```sh
printf '%s\n' '{"operation":"tools"}' | blood --frozen run --offline
```

If the locked packages are missing, run `blood pkg fetch` with approval. Verify [package.lock](package.lock) is unchanged and repeat the check. Stop if the toolchain or lock file differs.

Saving also requires [EPUBCheck 5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) at `/opt/homebrew/bin/epubcheck`. Homebrew installs Java with `brew install epubcheck`.

## Usage

Ask your agent to start with a read-only check.

> Inspect `/books/novel.epub`. List broken navigation links with their source files and targets.

> Preview a fix for the first broken link. Show the old and new targets before saving anything.

For direct integration, send this JSON to `blood --frozen run --offline` over stdin and close the stream.

```json
{
  "operation": "book.inspect",
  "source": "/books/novel.epub",
  "view": "full",
  "fingerprint_source": true
}
```

Check `ok`, then look for `kind: "toc"` in `documents[].links`. Report the document path, `href` and `status` for each broken target. Use [summary](references/inspection.md#inspection-views) for counts alone.

See the [operation guide](SKILL.md) and [save checks](references/save.md#save-a-new-file).

## Development

Run from the repository root.

```sh
blood --frozen test --engine native
blood --frozen check
blood --frozen lint
```

Use the offline check above to exercise stdin. The source checkout includes contributor instructions in `AGENTS.md` and packaging steps in `DEVELOPMENT.md`.

## License

MIT
