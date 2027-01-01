# Inspect an EPUB

Source paths must be absolute and identify regular files. Source parents may contain symlinks. The final source component cannot be a symlink. Destination checks have stricter path rules.

The probe reads up to 58 bytes. It checks the [OCF mimetype](https://www.w3.org/TR/epub-33/#sec-zip-container-mime) entry's signature, flags, compression, sizes, name, extra field length, value and CRC-32. A truncated archive can pass this check.

Inspection checks the header, ZIP directory and entry integrity, then reports the [package document](https://www.w3.org/TR/epub-33/#sec-package-doc) selected by `META-INF/container.xml`. It checks local resource paths, duplicate manifest IDs and resolved paths, missing resources and unresolved spine references. It never extracts files to disk.

The strict probe rejects unsupported flags. Full inspection also recognizes a narrow legacy ZIP layout with flags `0x0816` throughout, sequential matching headers, a stored mimetype and deflated resources. It normalizes the flags in the process-owned input buffer before applying the same ZIP, size and CRC checks. Report `normalized_zip_flags: true` as a compatibility warning. The source remains unchanged.

## Body text

Full and document views expose `body_sha256` for successfully scanned XHTML bodies. It hashes the concatenated UTF-8 bytes of text and CDATA content inside the body, including whitespace and original entity spellings. Tag boundaries, attributes and comments are excluded. Compare by document path after accounting for approved renames. A missing digest means unchecked. Verify spine order, images, links and visibility separately.

The package view lists manifest `cover_image_ids` and legacy `cover_declarations`. Compare these with the full manifest and [cover instructions](changes.md#catalog-and-covers).

## Compare archives

Use `book.compare` after saving or when reviewing two existing files. Supply known digests to pin either input.

```json
{
  "operation": "book.compare",
  "source": "/books/original.epub",
  "source_sha256": "<source digest>",
  "other": {"path": "/books/revision.epub"}
}
```

The response includes `source_sha256` and `other_sha256`. To guard the second file on replay, set `other.sha256`. Each category reports counts for `unchanged`, `added`, `removed`, `changed` and `unchecked`, with up to 16 examples of differences or unchecked paths.

- `bodies` compares [body text](#body-text) for matching XHTML paths. A missing digest or document issue counts as unchecked.
- `images`, `styles` and `navigation` compare uncompressed bytes of manifest images, CSS files and nav or NCX documents. An XHTML nav can also appear in bodies.
- `spine_before` and `spine_after` count reading order entries. `first_spine_change` gives the first zero-based difference in path or linearity, or null when equal.

A rename appears as removal and addition. Review those paths independently. Use inspection for metadata, broken links and inline styles. Matching text alone cannot establish that the text is visible.

## Inspection views

Select a `view` on `book.inspect`. The selection affects the work performed and the data returned.

| View | Checks | Response |
| --- | --- | --- |
| `package` | ZIP directory, header, container, OPF, manifest paths and spine | Metadata, field digests and counts with `all_entries_verified: false` |
| `summary` | Full inspection including payload CRCs and bounded document analysis | Counts, navigation trial and package fingerprint |
| `documents` | Whole-book checks and link resolution | Nested `summary` and matching `documents` with edit offsets |
| `full` (default) | Same checks as summary | Manifest, incoming references, binary headers and all document details |

For `documents`, supply `filter.paths` (1–32 exact archive paths), `filter.issue` (document issue or link status), or both. Both conditions must match when combined. Results keep archive order and include every link in each selected document. No match returns an empty list. Filtering reduces response size while preserving whole-book checks.

```json
{"operation":"book.inspect","source":"/absolute/path/book.epub","view":"documents","filter":{"issue":"not_in_manifest"}}
```

In a summary, `all_entries_verified` covers ZIP sizes and CRCs only. Check `document_issue_counts`, `link_issue_counts` and `navigation_trial.issue` separately.

Groups follow first occurrence. Use `code`, `count` and `first_path` to locate issues. Link groups include `first_kind` and, when available, `first_offset` in UTF-8 bytes. Pass the code to `filter.issue` for affected documents. Confirm spans against the guarded resource before editing.

## Source identity

Set `fingerprint_source: true` to hash the original file before ZIP flag normalization. Read `source_sha256` from `summary` in the `documents` view and from the top level otherwise. Pass it at the top level on later inspections, reads, searches and previews. Use 64 lowercase hexadecimal characters. `tools` and `container.probe` reject this field. Correct `INVALID_SOURCE_DIGEST` before retrying. On `STALE_SOURCE`, reinspect the book and review the plan again.

## Reading the report

- `metadata` preserves repeated Dublin Core fields and the modification timestamp in source order. Match `unique_identifier` against the identifier field's `id`. Identifier strings are reported as supplied.
- `covers` lists resources declared by the manifest's `cover-image` property or the legacy cover ID. Dimensions come from supported image headers. Zero means unavailable. Image pixels are never decoded.
- `documents` follows archive order. Join by path to recover spine order. XHTML headings, note counts, links and nested table of contents entries share one scan. NCX entries retain their label, target and level. Stylesheets, inline styles and SVG references share the same target checks.
- In full reports, `manifest[].binary` records uncompressed bytes and the detected header format for JPEG, PNG, GIF, WebP, TTF, OTF, WOFF and WOFF2. Images include pixel dimensions when available. Fonts include the declared table count and, for readable TTF or OTF `maxp` tables, the glyph count. Check `issue` for `INVALID_HEADER` or `MEDIA_TYPE_MISMATCH`. These checks cannot verify rendering, character coverage, licensing or complete file integrity.
- XHTML links include `area[href]`, `input[src]`, `track[src]` and `video[poster]`. A video with both `src` and `poster` produces two independent links. Use each link’s `kind` and byte span to identify its source.
- Each `manifest[].incoming[]` points to `documents[document].links[link]` in the same full report. Both indices start at zero. Repeated links and broken fragments retain their own sites when the resource path resolves. The list excludes external URLs and package roles such as spine and cover declarations.
- `no_direct_reference` lists manifest paths without a detected incoming link or recognized package role. Scripted references, escaped CSS, unsupported SVG attributes and indirect relationships can be missed. This list cannot establish that a resource is unused.

Join `spine[].idref` to `manifest[].id` in reading order. Include non-linear items. In `documents[].links`, select `toc` or `noteref` by kind. Use `level` for nesting.

An archive can pass inspection with document issues. Check each `issue` before using the results. Unreadable documents keep their paths and issue codes. Incoming fragments for these documents stay unchecked.

For mismatched tags, `mismatch.opening_offset` locates the opening tag and `mismatch.offset` locates the unexpected closing tag. Offsets count bytes from the start of the uncompressed document, including any UTF-8 BOM. When the XML scanner reaches EOF with an open XHTML element, `found` is empty and `offset` equals the resource size. Use `opening_offset` to read the surrounding source.

The first XHTML paragraph directly nested inside another is reported in `nested_paragraph` with `outer_offset` and `inner_offset`. Well-formed XML can still trigger `NESTED_PARAGRAPH_REVIEW`. Links and anchors remain available when parsing completes. Identical `id` and `xml:id` values on one element count as one anchor. External links are never fetched.

For local targets outside the manifest, `links[].archive_present` distinguishes an existing ZIP entry from a missing file. The field is absent for manifest targets, external URLs and unsupported paths. Preserve unlisted entries until their purpose is known.

## Repair evidence

The `documents` and `full` views expose optional byte positions in EPUB 2 and EPUB 3 XHTML. Each span uses an exclusive end. Pair it with the document’s `repair_sha256`. Use `resource.read` when the report lacks the exact original bytes.

| Field | Evidence |
| --- | --- |
| `list_runs[]` | Up to 64 groups of adjacent orphan list items. Each has `start`, `end` and an item count in `items`. Review list semantics before [wrapping a group](repairs.md#list-items). |
| `paragraph_boundaries[]` | Up to 64 unprefixed outer paragraphs. Each records `outer_offset`, the first nested paragraph or container at `child_offset`, and `closing_offset` when a closing tag was seen. |
| `legacy_doctype_span` and `legacy_doctype` | Byte range and exact source text of a recognized XHTML 1.0 Strict or XHTML 1.1 public declaration |
| `empty_title_offset` | Insertion point inside the first directly paired empty head title. Whitespace, comments and self-closing tags are excluded. |
| `links[].stylesheet_span` | Complete self-closing stylesheet link in the head with only `href`, `rel` and optional `type`. Check the link status separately. |

These positions identify syntax only. Preserve valid EPUB 2 declarations until an upgrade is intended. Check for a replacement stylesheet before considering removal. Use a verified heading or navigation label for a title.

## Review findings

Inspection returns `reviews` when it detects a pattern worth checking. Each code has a count, the first affected archive path and, when available, the zero-based opening tag byte offset. The package view covers OPF findings only. All other views include document and link findings. Candidate summaries reflect the rebuilt archive.

| Code | Evidence | Related EPUBCheck ID |
| --- | --- | --- |
| `EPUB2_META_PROPERTY` | EPUB 2 metadata uses a nonempty `property` on an OPF `meta` element | RSC-005 |
| `EMPTY_TITLE`, `MISSING_TITLE` | EPUB 3 XHTML has a blank head title or no recognized head title | RSC-005 |
| `LEGACY_TABLE_ATTRIBUTE` | EPUB 3 table spacing or cell width uses a legacy attribute | RSC-005 |
| `NONLINEAR_UNREACHED` | No resolved hyperlink chain from the EPUB 3 navigation document or linear spine items reaches this non-linear entry. Incomplete scans can hide links. | OPF-096 |
| `LEGACY_TOURS` | EPUB 3 package retains a top-level tours element | RSC-005 |
| `LEGACY_HTML_DOCTYPE` | EPUB 3 XHTML retains a recognized public XHTML declaration | HTM-004 |
| `NAMED_NBSP` | EPUB 3 XHTML text uses a named nonbreaking space. Counted once per document | RSC-016 |
| `DUPLICATE_COVER_RESOURCE` | Two recognized legacy cover declarations reference the same image | OPF-074 |
| `MISSING_ARCHIVE_TARGET` | A resolved local path is absent from both the manifest and the ZIP | RSC-007 |
| `NCX_UID_MISMATCH` | The first `dtb:uid` in the spine NCX differs from the OPF identifier selected by `unique-identifier` | NCX-001 |
| `NCX_PLAY_ORDER_ZERO` | A navPoint uses zero. Review the intended playback order before editing. | RSC-005 |
| `NCX_PLAY_ORDER_CONFLICT` | Numeric `playOrder` values differ from the first value for the same XML-decoded navPoint target | RSC-005 |
| `NCX_PLAY_ORDER_REUSED` | A navPoint reuses a sequence number for a different target | RSC-005 |
| `NCX_PLAY_ORDER_GAP` | The observed sequence skips a number, accounting for a start at zero or one | RSC-005 |
| `BLOCK_IN_PARAGRAPH` | A paragraph directly contains a div, list or table | RSC-005 |
| `LIST_ITEM_PARENT` | A list item is directly under body, a supported block container, p or another li | RSC-005 |

Compare `related_check` with validator output. Review, link and validator counts overlap.

The NCX comparison uses literal navPoint targets. Gap checks require numeric orders for every point and skip documents with pageTarget or navTarget entries. The gap finding counts once per affected NCX. See [NCX repairs](repairs.md#ncx).

## Style and SVG references

| Link kind | Source |
| --- | --- |
| `url` | A simple `url(...)` in a standalone stylesheet, with a byte offset |
| `import` | A quoted CSS `@import` target |
| `style` | A URL in a style attribute, CSS style block or supported SVG presentation attribute |
| `svg-image`, `svg-use`, `svg-a` | SVG image, reuse and hyperlink targets |

The XML scan handles inline SVG and manifest resources declared as `image/svg+xml`. An unprefixed `href` takes precedence over an XLink attribute bound to the XLink namespace. Fragment checks use IDs from the target document. Presentation attributes include `fill`, `stroke`, `filter`, `mask` and `clip-path`. CSS and SVG data URLs are skipped. The tool never loads imports or external URLs from the network.

When present, `value_span` covers the raw UTF-8 bytes from `start` through `end` exclusive, excluding quotes. XML attribute values may contain entities that differ from the decoded `href`. XHTML, SVG, NCX and standalone CSS can expose spans. Embedded CSS does not. Standalone stylesheet `url` records carry offsets for URL repair previews. Locate declaration offsets with `content.search` or `resource.read`. XML decoding can change byte positions in embedded styles. Unsupported CSS URL syntax can leave the containing document unchecked. Inspect its issue before interpreting missing references.

For standalone stylesheets, `kind: "url"` with `font_source: true` marks a direct URL in a top-level `@font-face` source descriptor. The scanner accepts surrounding comments and ASCII case variations. It omits the flag for embedded styles, nested rules and URLs inside other functions. Check the target, font format, fallback order, glyph coverage and rights before proposing a [font edit](repairs.md#typed-edits).

## Text queries

```json
{
  "operation": "content.search",
  "source": "/absolute/path/book.epub",
  "search": {
    "query": "chapter",
    "limit": 5
  }
}
```

`content.search` matches 1–256 UTF-8 bytes literally in source order within each resource. Matches are case-sensitive and non-overlapping. Markup, entities and CSS remain intact. Supply a path to search one resource or omit it for manifest order. The default limit is 10 hits, adjustable from 1 to 32. An extra match sets `truncated`. Each hit includes a short context and a byte offset from the beginning of the resource.

Use an exact manifest path or the inspected `opf` path for `resource.read`. For OPF pages, `sha256` equals the inspected `opf_sha256`. The offset defaults to zero and must fall on a UTF-8 boundary. Pages contain up to 4,096 bytes by default. Choose a limit from 4 to 16,384 bytes. Reuse the returned SHA-256 for subsequent reads. At EOF there is no further offset.

```json
{
  "operation": "resource.read",
  "source": "/absolute/path/book.epub",
  "read": {
    "path": "OPS/chapter.xhtml",
    "offset": 0,
    "limit": 4096,
    "sha256": "<resource digest>"
  }
}
```

Continue at `next_offset` with the same digest. Refine a truncated search before drawing conclusions. On `STALE_RESOURCE`, repeat the search or initial read.

Use `read` for one page or `reads` for an array of 1–32 pages. A batch accepts up to 65,536 requested bytes across all limits, including defaults and repeated ranges. Each distinct resource counts once toward the 16 MiB decoded budget. The 128 KiB JSON input limit still applies.

```json
{
  "operation": "resource.read",
  "source": "/books/sample.epub",
  "reads": [
    {
      "path": "OPS/a.xhtml",
      "limit": 1024
    },
    {
      "path": "OPS/book.opf",
      "limit": 512
    },
    {
      "path": "OPS/a.xhtml",
      "offset": 120,
      "limit": 512
    }
  ]
}
```

Byte 120 must start a UTF-8 character. Match `pages` to requests in order. `resources` counts distinct entries. If any range or digest fails, the whole batch fails. Split oversized batches without dropping guards.

Both operations read the ZIP into memory and decode selected manifest XHTML, NCX, SVG and CSS entries only, in addition to the container and package. UTF-8 is required. The limits are 4 MiB per text entry and 16 MiB per search. A successful query leaves `all_entries_verified` false.
