# EPUBKit

EPUBKit is a [Blood](https://github.com/anomalyco/blood) skill for AI agents. Inspect an EPUB, preview a repair, then save a validated EPUB 3.3 copy under a new name. The original stays untouched.

## Feature

- **Inspect** metadata, reading order, navigation, images, fonts and broken links.
- **Search** XHTML, CSS, SVG and NCX source with byte offsets for precise edits.
- **Preview** metadata changes, markup repairs, resource moves and EPUB 2 upgrades in memory.
- **Save** the reviewed bytes only after EPUBCheck passes without warnings.

## Install

Use [Blood 0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28) on Apple Silicon with macOS 15 or later and Xcode Command Line Tools.

1. Clone this repository into your agent’s skills directory as `epubkit`, or extract the complete `epubkit/` folder from `epubkit.zip`.
2. From that folder, check that the skill runs offline.

```sh
printf '%s\n' '{"operation":"tools"}' | blood --frozen run --offline
```

If the locked packages are missing, run `blood pkg fetch` with approval. Verify [package.lock](package.lock) is unchanged and repeat the check. Stop if the toolchain or lock file differs.

Saving also requires [EPUBCheck 5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) at `/opt/homebrew/bin/epubcheck`. Homebrew installs Java with `brew install epubcheck`.

## Usage

Ask your agent to start with a read-only check.

> Inspect `/books/novel.epub`. List broken navigation links with their source files and targets.

> Preview a fix for the first broken link. Show the old and new targets before saving anything.

For direct integration, send one JSON request to the same command over stdin.

```json
{
  "operation": "book.inspect",
  "source": "/books/novel.epub",
  "view": "summary",
  "fingerprint_source": true
}
```

Check `ok`, then review document issues and unresolved links. See the [operation guide](SKILL.md) for request examples and [save checks](references/save.md#save-a-new-file).

## Development

Run from the repository root.

```sh
blood --frozen test --engine native
blood --frozen check
blood --frozen lint
```

Use the offline check above to exercise stdin. The source checkout includes contributor instructions in `AGENTS.md` and packaging steps in `DEVELOPMENT.md`.

## License

[MIT](LICENSE) © 2026 LINYICo
