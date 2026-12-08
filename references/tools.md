# Implemented commands

- epubkit doctor: report Python, project packages and system tool availability.
- epubkit tools: list implemented write operations; use --schema for the request contract.
- epubkit inspect BOOK --digest: return the declared version, package path, Dublin Core metadata and source SHA-256. Omit --digest for a lightweight read.
- epubkit execute REQUEST.json: apply an ordered list of exact metadata replacements to a distinct output path.
- epubkit validate BOOK: run official EPUBCheck with a JSON report.

The initial implementation supports exact, single-match replacement of existing title, creator, description, publisher, subject and rights values. It refuses ambiguous matches, unknown operations, changed source digests, unsupported protection and output collisions. For EPUB 3 it also updates the required modification timestamp when a change occurs. Changes to the unique identifier, navigation, resources and content are not yet implemented.

Request example:

```json
{
  "source": "/path/book.epub",
  "output": "/path/edited.epub",
  "source_sha256": "REPLACE_WITH_INSPECT_DIGEST",
  "operations": [
    {"field": "title", "expected": "Old title", "value": "New title"}
  ]
}
```

An unchanged plan returns the source without creating an output. The report states that it was not validated. The first slice does not support durable preview or overwrite.

Validation failures return a nonzero exit code and include the structured EPUBCheck report when available. An EPUB 3 integration test runs when EPUBCheck is installed; the unit tests use a simulated validator to isolate transaction behavior.
