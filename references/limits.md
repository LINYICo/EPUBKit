# Limits and recovery

## Limits

- One UTF-8 JSON request up to 128 KiB including whitespace.
- ZIP input up to 128 MiB, 10,000 entries, 64 MiB per expanded entry and 512 MiB expanded in total.
- One rendition with a UTF-8 container and OPF, each up to 4 MiB. Up to 64 nested elements, 128 attributes per tag, 128 active namespace bindings and 256 KiB per XML token.
- OPF versions `2.0` and `3.0`, up to 10,000 manifest items and 10,000 spine references. Paths and hrefs up to 4,096 bytes.
- Up to 4,096 metadata fields. XHTML, NCX, SVG and CSS analysis uses up to 4 MiB per file and 16 MiB total in archive order. IDs, links and headings share a budget of 30,000 records per file and 100,000 per book. Exceeding a content budget reports `CONTENT_LIMIT` for the affected file.
- Unsupported cases include mimetype data descriptors, DTDs other than a simple HTML doctype or the recognized XHTML 1.0 Strict, XHTML 1.1 and NCX 2005-1 public declarations, `xml:base`, remote resources and manifest URLs with queries or fragments.

XML offsets count bytes from the beginning of each original resource, including any leading UTF-8 BOM. An XML declaration must start at byte zero or immediately after that BOM. The reader rejects reserved `xml` processing instruction targets elsewhere and accepts only XML whitespace in text outside the root element.

Review note semantics and rendering separately. The [save procedure](save.md#save-a-new-file) runs EPUBCheck for conformance.

## Error recovery

A failed request returns `ok: false`, a stable `error.code` and an `error.recovery` hint. The hint describes the next check. It never authorizes edits or automatic retries.

| Recovery | Agent action |
| --- | --- |
| `correct_request` | Check the operation, shape, limits, order and offsets. |
| `review_destination` | Check the proposed name and its parent directories. Leave existing entries untouched. |
| `inspect_stage` | Run `candidate.status` before retrying. Check `written` even on failure. |
| `check_validator` | Check the [save requirements](../README.md#install). `JAVA_VERSION` means the Homebrew JDK release file is missing, unreadable or mismatched. For `EPUBCHECK_REPORT_LIMIT`, follow the [report limits](save.md#review-a-rejection). |
| `check_source` | Confirm the absolute path, file type, size and access. |
| `inspect_package` | Read the package view and compare the original fields again. |
| `inspect_full` | Refresh resource or navigation evidence. For a stale text page, repeat the original search or read. |
| `review_source` | Inspect the relevant document or field and leave ambiguous changes pending. |
| `reduce_scope` | Check byte and edit limits. Keep dependent edits together. |
| `stop` | Report the code and preserve the source. For `UNSUPPORTED_PLATFORM`, check native arm64, macOS 27+ and SME availability. The same code covers a failed system probe. |
