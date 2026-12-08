# Implemented commands

- `epubkit doctor`: report environment.
- `epubkit tools --schema`: list implemented operations and their request schema.
- `epubkit inspect BOOK --digest --cover-digest`: inspect metadata, declared cover and source/cover SHA-256. Omit digest flags for lightweight reads.
- `epubkit execute REQUEST.json`: apply ordered operations, validate once, publish to a new path.
- `epubkit validate BOOK`: official EPUBCheck report.

## Edit operations

All requests bind the source SHA-256 and require a distinct output.

- metadata.replace: field, expected, value (the operation tag may be omitted for compatibility).
- metadata.add: field, expected_count, value; existing duplicate values are rejected.
- metadata.remove: field, expected; exactly one plain-text match. Identified metadata and the last title or language cannot be removed.
- cover.replace: resource, expected_sha256, image (local file), image_sha256. Requires an existing EPUB 2 or EPUB 3 declared cover and the same raster media type. Existing URI, manifest ID, and all references remain unchanged. No automatic conversion or image recompression.

Supported metadata fields are exposed by tools. Identifier changes, arbitrary OPF extensions, cover insertion/removal, SVG replacement and persistent previews are not yet supported.

An unchanged request returns the source without validation or output. Invalid or ambiguous targets, changed source/image digests, validation failure, and output collisions abort publication.
