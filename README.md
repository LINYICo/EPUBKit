# EPUBKit

Read-only EPUB inspection for agents, written in Blood. [SKILL.md](SKILL.md) describes the request protocol.

## Environment

Use [Blood 0.0.25](https://github.com/anomalyco/blood/releases/tag/v0.0.25) on Apple Silicon macOS 15 or newer with Xcode Command Line Tools. The compiler is pre-alpha. The [package](package.blood) pins the toolchain and grants filesystem, standard stream and randomness capabilities. Randomness seeds the hash tables for untrusted IDs and paths.

The [lock file](package.lock) pins the official [zip](https://github.com/anomalyco/blood/tree/v0.0.25/pkg/zip) and [xml](https://github.com/anomalyco/blood/tree/v0.0.25/pkg/xml) packages. Blood manages its build cache. No Python environment or background service is required.

## Scope

| Operation | Evidence returned on success |
| --- | --- |
| `tools` | Available operation names |
| `container.probe` | Matching first ZIP header and file size |
| `book.inspect` | OPF path, declared package version, manifest and ordered spine |

Both file operations require an absolute regular file path. They refuse final-component symlinks. Parent directories may contain symlinks.

The probe reads up to 58 bytes. It checks the [OCF mimetype](https://www.w3.org/TR/epub-33/#sec-zip-container-mime) entry's signature, flags, compression, sizes, name, extra field length, value and CRC-32. A truncated archive can pass this check.

Inspection includes the probe, checks the ZIP directory and entry integrity, then reports the [package document](https://www.w3.org/TR/epub-33/#sec-package-doc) selected by `META-INF/container.xml`. It checks local resource paths, duplicate manifest IDs and resolved paths, missing resources and unresolved spine references. It never extracts files to disk.

### Limits

- ZIP input up to 128 MiB, 10,000 entries, 64 MiB per expanded entry and 512 MiB expanded in total.
- One rendition with a UTF-8 container and OPF, each up to 4 MiB. Up to 64 nested elements, 128 attributes per tag, 128 active namespace bindings and 256 KiB per XML token.
- OPF versions `2.0` and `3.0`, up to 10,000 manifest items and 10,000 spine references. Paths and hrefs up to 4,096 bytes.
- Unsupported cases include mimetype data descriptors, DTDs, `xml:base`, remote resources and manifest URLs with queries or fragments.

The XML reader checks selected structure and references. It does not validate all XML rules, interpret chapter content, assess rendering or establish EPUB conformance. Use official [EPUBCheck](https://github.com/w3c/epubcheck/releases/latest) separately for conformance checks.

## Verification

Run `blood --frozen test --engine native`, `blood --frozen check` and `blood --frozen lint`. Tests use synthetic data. Exercise the process separately with a JSON request over stdin.
