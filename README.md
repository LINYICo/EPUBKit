# EPUBKit

Agent-first EPUB tools written in Blood. This local development milestone provides tool discovery and a read-only EPUB header probe through [SKILL.md](SKILL.md).

## Environment

The target is Apple Silicon macOS 15 or newer with Xcode Command Line Tools. Use the [official Blood 0.0.25 release](https://github.com/anomalyco/blood/releases/tag/v0.0.25). The compiler is pre-alpha. The [package](package.blood) pins its version and grants filesystem and standard stream capabilities. The [lock file](package.lock) has no package dependencies.

The agent runs the source locally. Blood manages its build cache. No standalone application, Python environment or background service is required. Official [EPUBCheck](https://github.com/w3c/epubcheck/releases/latest) runs separately for full validation.

## Scope

The probe reads up to 58 bytes from a regular file. It checks the ZIP local header signature, flags, compression, sizes, first entry name, extra field length, media type and CRC-32. It refuses final-component symlinks. Parent directories may contain symlinks.

A matching prefix can occur in an incomplete archive. The probe does not read the central directory, resolve the package document, inspect chapters or modify files. Data descriptors are outside this first implementation.

## Verification

Run the native tests with `blood --frozen test --engine native`. Filesystem tests require the native test engine. Run `blood --frozen check` and `blood --frozen lint` before committing.

Reviewed 2026-12-28 against [Blood packages](https://github.com/anomalyco/blood/blob/v0.0.25/docs/guide/packages.md) and [EPUB 3.3 OCF mimetype requirements](https://www.w3.org/TR/epub-33/#sec-zip-container-mime).
