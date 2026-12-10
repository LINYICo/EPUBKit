# EPUBKit

Agent-first EPUB editing and creation for macOS. EPUBKit provides deterministic native operations, strict JSON contracts, and validated publication. The agent makes editorial decisions.

[![Checks](https://github.com/LINYICo/EPUBKit/actions/workflows/check.yml/badge.svg)](https://github.com/LINYICo/EPUBKit/actions/workflows/check.yml) [![Cloud verification](https://github.com/LINYICo/EPUBKit/actions/workflows/cloud-verification.yml/badge.svg)](https://github.com/LINYICo/EPUBKit/actions/workflows/cloud-verification.yml) [![Real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/workflows/real-books.yml/badge.svg)](https://github.com/LINYICo/EPUBKit/actions/workflows/real-books.yml)

## Features

| Area | Capabilities |
| --- | --- |
| Inspect | Metadata, cover, reading order, navigation, resources, static references |
| Edit | Guarded XHTML text and node edits, metadata, cover, chapters and navigation |
| Style | External, embedded and inline CSS edits; static selector and authored style diagnostics |
| Optimize | Licensed font inspection, subset, conversion and embedding; explicit asset conversion and removal |
| Create | Reflowable or fixed-layout EPUB from TXT, JSON, HTML and XHTML |
| Draft | Revision-bound SQLite workspaces, native editing, backup, recovery and publication |
| Export | TXT, JSON, HTML and XHTML with explicit loss reporting |
| Publish | Ordered transactions, previews, digest checks, EPUBCheck and atomic output |

EPUB 3.3 is the only write target (OPF version 3.0). EPUB 2 is supported as migration input.

## Getting started

Follow the [environment guide](references/environment.md) to configure project-local uv, Python and the latest stable EPUBCheck validator (minimum 5.4.0).

```sh
.venv/bin/epubkit doctor --smoke
.venv/bin/epubkit tools --schema
.venv/bin/epubkit inspect book.epub --digest
.venv/bin/epubkit query request.json
.venv/bin/epubkit execute plan.json
.venv/bin/epubkit validate output.epub
```

Use the current JSON schemas to construct requests. See the [agent workflow](SKILL.md) and [tool reference](references/tools.md) for query parameters, operation preconditions and supported subsets.

Existing books use native ZIP/XML/CSS transactions. New books can use a persistent `.epubkit` draft; see the [workspace guide](docs/SQLite.md).

## Safety and limits

Original files are preserved by default. Overwriting the source requires explicit authorization and its current SHA-256. Prepared candidates remain unpublished and unvalidated until approved. Modified publications must pass the current stable validator, except for explicitly authorized, narrowly matched existing errors in eligible EPUB 3 inputs.

EPUBCheck may accept newer-standard features; successful validation alone does not establish strict EPUB 3.3 conformance. Static analysis does not establish computed styles, font shaping, reader appearance or complete dynamic references. Unsupported structures, uncertain reference coverage, DRM and signatures can block edits. No automatic typography or content cleanup is applied.

## Documentation

| Document | Purpose |
| --- | --- |
| [SKILL.md](SKILL.md) | Agent workflow |
| [Tool reference](references/tools.md) | Commands, contracts and safety boundaries |
| [Environment](references/environment.md) | Setup and verification |
| [Architecture](docs/ARCHITECTURE.md) | Code structure and data flow |
| [SQLite workspace](docs/SQLite.md) | Draft persistence and recovery |
| [Roadmap](docs/ROADMAP.md) | Remaining work and acceptance criteria |
| [Benchmarks](benchmarks/README.md) | Measurements and evidence |
| [AGENTS.md](AGENTS.md) | Development rules |
| [Changelog](CHANGELOG.md) | Development history |

## License

[MIT](LICENSE). Dependencies and sample publications retain their own licenses.
