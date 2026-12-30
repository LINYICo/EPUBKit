# EPUBKit

Agent-first EPUB inspection, editing and validated save-as in Blood. [SKILL.md](SKILL.md) describes the request protocol.

## Use the skill

Extract `epubkit.zip` into a skill directory supported by your agent. Keep the entire `epubkit/` folder together. Ask the agent to inspect a local EPUB before requesting edits. Specify a new output path when saving.

## Environment

Use [Blood 0.0.28](https://github.com/anomalyco/blood/releases/tag/v0.0.28) on Apple Silicon macOS 15 or newer with Xcode Command Line Tools. The compiler is pre-alpha. The [package](package.blood) pins the toolchain and grants filesystem, standard stream, randomness and process capabilities. Only the save path runs a child process. Randomness seeds the hash tables for untrusted IDs and paths.

The [lock file](package.lock) pins the official [zip](https://github.com/anomalyco/blood/tree/v0.0.28/pkg/zip) and [xml](https://github.com/anomalyco/blood/tree/v0.0.28/pkg/xml) packages. Blood manages its build cache. No Python environment or background service is required.

On first use, run the tools discovery request from the extracted folder with `blood --frozen run --offline`. Reuse the pinned compiler and cached packages. If Blood reports an uncached dependency, ask before fetching. With approval, use `blood pkg fetch` in the extracted folder, verify that `package.lock` is unchanged and repeat the frozen offline check. Stop on a changed lock or toolchain mismatch. The ZIP contains no compiler, dependency cache or validator.

Saving requires the Homebrew installation of [EPUBCheck 5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) at `/opt/homebrew/bin/epubcheck`. Check the [latest stable release](https://github.com/w3c/epubcheck/releases/latest) before publication. A release change requires reviewing the pinned validator version. No network lookup runs inside EPUBKit.

## Scope

| Operation | Evidence returned on success |
| --- | --- |
| `tools` | Available operation names |
| `candidate.prepare` | First candidate summary, archive digest and proposed path check in one request |
| `candidate.stage` | Private, unvalidated copy of a reviewed candidate |
| `candidate.recover` | Restored stage after checking the exact interrupted prefix |
| `candidate.save` | Validated EPUB 3.3 output under a new name |
| `candidate.status` | Source, stage and destination digest comparisons |
| `candidate.discard` | Removal of a matching private stage |
| `destination.check` | Replayed candidate summary and a read-only check for an unused destination |
| `container.probe` | Matching first ZIP header and file size |
| `book.inspect` | Package, metadata, manifest, spine, covers, navigation and reference checks |
| `resource.read` | One UTF-8 page or an ordered batch of ranges with per-resource fingerprints |
| `content.search` | Literal source matches with paths, byte offsets and surrounding text |
| `changes.preview` | Metadata, resource edits and manifest changes checked together |
| `metadata.preview` | One proposed text replacement, old and new OPF fingerprints, and write status |
| `upgrade.preview` | Guarded EPUB 2 package and navigation migration trial targeting EPUB 3.3 |
| `repair.preview` | Guarded XHTML, NCX and CSS replacements with a final digest per resource |

Source paths must be absolute and identify regular files. Source parents may contain symlinks. The final source component cannot be a symlink. Destination checks have stricter path rules.

The probe reads up to 58 bytes. It checks the [OCF mimetype](https://www.w3.org/TR/epub-33/#sec-zip-container-mime) entry's signature, flags, compression, sizes, name, extra field length, value and CRC-32. A truncated archive can pass this check.

Inspection checks the header, ZIP directory and entry integrity, then reports the [package document](https://www.w3.org/TR/epub-33/#sec-package-doc) selected by `META-INF/container.xml`. It checks local resource paths, duplicate manifest IDs and resolved paths, missing resources and unresolved spine references. It never extracts files to disk.

The strict probe rejects unsupported flags. Full inspection also recognizes a narrow legacy ZIP layout with flags `0x0816` throughout, sequential matching headers, a stored mimetype and deflated resources. It normalizes the flags in the process-owned input buffer before applying the same ZIP, size and CRC checks. Report `normalized_zip_flags: true` as a compatibility warning. The source remains unchanged.

### Inspection views

Select a `view` on `book.inspect`. The selection affects the work performed and the data returned.

| View | Checks | Response |
| --- | --- | --- |
| `package` | ZIP directory, header, container, OPF, manifest paths and spine | Metadata, field digests and counts with `all_entries_verified: false` |
| `summary` | Full inspection including payload CRCs and bounded document analysis | Counts, navigation trial and package fingerprint |
| `full` (default) | Same checks as summary | Original detailed report, including link targets and document diagnostics |

In a summary, `all_entries_verified` covers ZIP sizes and CRCs. Check `document_issues`, `unresolved_links` and the navigation trial separately. A skipped or unsupported document still counts as a document issue. When nonempty, `document_issue_counts` and `link_issue_counts` group these totals by code in first-seen order. Each group has a `code` and a `count`. Resolved and external links are excluded. The summary skips cover dimensions, heading text and ordinary link labels while keeping the NCX labels needed for the navigation trial.

### Source identity

On any `book.inspect` view, set `fingerprint_source` to `true` to receive `source_sha256`. This is the SHA-256 of the entire input file, calculated before ZIP flag normalization. The package view still skips unrelated entry checks.

Pass the digest as a top-level `source_sha256` on subsequent inspections, reads, searches or previews. Use 64 lowercase hexadecimal characters. `tools` and `container.probe` do not accept this field. A malformed digest returns `INVALID_SOURCE_DIGEST`. A changed file returns `STALE_SOURCE` before ZIP parsing, even if the OPF and selected chapter are unchanged. Reinspect and review the plan before proceeding.

Inspection can omit both fields. Asset operations, typed edits, cover merges and candidate replay require `source_sha256`. A request using either guard or fingerprinting hashes the same bytes used for parsing once. OPF, navigation, field and resource checks still apply. The guard covers the bytes read by this request. It cannot prevent later filesystem changes or authorize a write.

### Reading the report

- `metadata` preserves repeated Dublin Core fields and the modification timestamp in source order. Match `unique_identifier` against the identifier field's `id`. Identifier strings are reported as supplied.
- `covers` lists resources declared by the manifest's `cover-image` property or the legacy cover ID. Dimensions come from supported image headers. Zero means unavailable. Image pixels are never decoded.
- `documents` follows archive order. Join by path to recover spine order. XHTML headings, note counts, links and nested table of contents entries share one scan. NCX entries retain their label, target and level. Stylesheets, inline styles and SVG references share the same target checks.
- In full reports, `manifest[].binary` records uncompressed bytes and the detected header format for JPEG, PNG, GIF, WebP, TTF, OTF, WOFF and WOFF2. Images include pixel dimensions when available. Fonts include the declared table count and, for readable TTF or OTF `maxp` tables, the glyph count. Check `issue` for `INVALID_HEADER` or `MEDIA_TYPE_MISMATCH`. These checks cannot verify rendering, character coverage, licensing or complete file integrity.
- XHTML links include `area[href]`, `input[src]`, `track[src]` and `video[poster]`. A video with both `src` and `poster` produces two independent links. Use each link’s `kind` and byte span to identify its source.
- Each `manifest[].incoming[]` points to `documents[document].links[link]` in the same full report. Both indices start at zero. Repeated links and broken fragments retain their own sites when the resource path resolves. The list excludes external URLs and package roles such as spine and cover declarations.
- `no_direct_reference` lists manifest paths without a detected incoming link or recognized package role. Scripted references, escaped CSS, unsupported SVG attributes and indirect relationships can be missed. This list cannot establish that a resource is unused.

An archive can pass inspection with document issues. Check each `issue` before using the results. Unreadable documents keep their paths and issue codes. Incoming fragments for these documents stay unchecked. For mismatched tags, `mismatch.opening_offset` locates the opening tag and `mismatch.offset` locates the unexpected closing tag. Offsets count bytes from the start of the uncompressed document, including any UTF-8 BOM. When the XML scanner reaches EOF with an open XHTML element, `found` is empty and `offset` equals the resource size. Use `opening_offset` to read the surrounding source.

The first XHTML paragraph directly nested inside another is reported in `nested_paragraph` with `outer_offset` and `inner_offset`. Well-formed XML can still trigger `NESTED_PARAGRAPH_REVIEW`. Links and anchors remain available when parsing completes. External links are never fetched.

### Review findings

Inspection returns `reviews` when it detects a pattern worth checking. Each code has a count, the first affected archive path and, when available, the zero-based opening tag byte offset. The package view covers OPF findings only. Full and summary views include document and link findings. Candidate summaries reflect the rebuilt archive.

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
| `NCX_PLAY_ORDER_CONFLICT` | Numeric `playOrder` values differ from the first value for the same XML-decoded navPoint target | RSC-005 |
| `NCX_PLAY_ORDER_REUSED` | A navPoint reuses a sequence number for a different target | RSC-005 |
| `NCX_PLAY_ORDER_GAP` | The observed sequence skips a number, accounting for a start at zero or one | RSC-005 |
| `BLOCK_IN_PARAGRAPH` | A paragraph directly contains a div, list or table | RSC-005 |
| `LIST_ITEM_PARENT` | A list item is directly under body, div, p or another li | RSC-005 |

`related_check` helps correlate independent EPUBCheck output. One element can trigger several validator messages. A missing target also contributes to unresolved links. Do not sum these counts or infer conformance from an empty list. Reviews alone preserve parsed anchors and navigation evidence. The NCX comparison uses literal navPoint targets. Gap checks require numeric orders for every point and skip documents with pageTarget or navTarget entries. A gap counts once per affected NCX. Inspection leaves navigation intact. The full report provides [editable byte ranges](#repair-preview) where supported.

### Style and SVG references

| Link kind | Source |
| --- | --- |
| `url` | A simple `url(...)` in a standalone stylesheet, with a byte offset |
| `import` | A quoted CSS `@import` target |
| `style` | A URL in a style attribute, CSS style block or supported SVG presentation attribute |
| `svg-image`, `svg-use`, `svg-a` | SVG image, reuse and hyperlink targets |

The XML scan handles inline SVG and manifest resources declared as `image/svg+xml`. An unprefixed `href` takes precedence over an XLink attribute bound to the XLink namespace. Fragment checks use IDs from the target document. Presentation attributes include `fill`, `stroke`, `filter`, `mask` and `clip-path`. CSS and SVG data URLs are skipped. The tool never loads imports or external URLs from the network.

When present, `value_span` covers the raw UTF-8 bytes from `start` through `end` exclusive, excluding quotes. XML attribute values may contain entities that differ from the decoded `href`. XHTML, SVG, NCX and standalone CSS can expose spans. Embedded CSS does not. Standalone stylesheet `url` records carry offsets for URL repair previews. Locate declaration offsets with `content.search` or `resource.read`. XML decoding can change byte positions in embedded styles. Unsupported CSS URL syntax can leave the containing document unchecked. Inspect its issue before interpreting missing references.

### Error recovery

A failed request returns `ok: false`, a stable `error.code` and an `error.recovery` hint. The hint describes the next check. It never authorizes edits or automatic retries.

| Recovery | Agent action |
| --- | --- |
| `correct_request` | Check the operation, shape, limits, order and offsets. |
| `review_destination` | Check the proposed name and its parent directories. Leave existing entries untouched. |
| `inspect_stage` | Run `candidate.status` before retrying. Check `written` even on failure. |
| `check_validator` | Verify the Homebrew executable, pinned version and Java runtime. |
| `check_source` | Confirm the absolute path, file type, size and access. |
| `inspect_package` | Read the package view and compare the original fields again. |
| `inspect_full` | Refresh resource or navigation evidence. For a stale text page, repeat the original search or read. |
| `review_source` | Inspect the relevant document or field and leave ambiguous changes pending. |
| `reduce_scope` | Check byte and edit limits. Keep dependent edits together. |
| `stop` | Report the code and preserve the source. This includes unknown failures. |

### Text queries

Use an exact manifest path or the inspected `opf` path for `resource.read`. OPF reads reuse the parsed package buffer and return `opf_sha256` as the page digest. The offset defaults to zero and must fall on a UTF-8 boundary. Pages contain up to 4,096 bytes by default. Choose a limit from 4 to 16,384 bytes. Reuse the returned SHA-256 for subsequent reads. At EOF there is no further offset.

Use `read` for one page or `reads` for an array of 1–32 pages. A batch accepts up to 65,536 requested bytes across all limits, including defaults and repeated ranges. Each distinct resource counts once toward the 16 MiB decoded budget. The 128 KiB JSON input limit still applies.

```json
{"operation":"resource.read","source":"/books/sample.epub","reads":[{"path":"OPS/a.xhtml","limit":1024},{"path":"OPS/book.opf","limit":512},{"path":"OPS/a.xhtml","offset":120,"limit":512}]}
```

The example assumes byte 120 starts a UTF-8 character. Use offsets from scan results or previous pages. The response includes `resources` (distinct entries) and `pages` in request order. Each page has the single-read schema. Repeated paths share decoding and hashing within the request. Every supplied page digest must match. A failed batch returns one error without partial results. For `READ_COUNT` or `CONTENT_LIMIT`, reduce the batch or the page limits. Split a failing batch to isolate a bad range, preserving all digest guards.

`content.search` matches 1–256 UTF-8 bytes literally in source order within each resource. Matches are case-sensitive and non-overlapping. Markup, entities and CSS remain intact. Supply a path to search one resource or omit it for manifest order. The default limit is 10 hits, adjustable from 1 to 32. An extra match sets `truncated`. Each hit includes a short context and a byte offset from the beginning of the resource.

Both operations read the ZIP into memory and decode selected manifest XHTML, NCX, SVG and CSS entries only, in addition to the container and package. UTF-8 is required. The limits are 4 MiB per text entry and 16 MiB per search. A successful query leaves `all_entries_verified` false.

### Metadata preview

The [skill](SKILL.md#metadata-preview) can preview a replacement for one plain-text title, creator, publisher, description, subject or rights field. The request must match the inspected OPF SHA-256, metadata index, field name and original value. Supply the original text as `before` or its UTF-8 SHA-256 as `before_sha256`. The package view returns these digests in metadata order as `field_sha256`. Fields containing markup or CDATA are excluded.

The tool escapes the replacement, splices it into the original OPF bytes in memory and parses the proposed package again relative to its original directory. It verifies the new value and returns the proposed OPF SHA-256. The rest of the archive undergoes integrity checks without another chapter analysis. A preview on an EPUB 2 package does not convert it to EPUB 3.

### In-memory checks

- For EPUB 2, `book.inspect` follows the spine's NCX ID. The `navigation_trial` builds an XHTML table of contents in memory, assuming the same directory as the NCX. It reads the result back and compares every label, target, level and position. Only resolved targets and up to 29 levels are supported. The fingerprint covers the generated XHTML. This check excludes page lists and other NCX features.
- For EPUB 3, `metadata.preview` and `changes.preview` run a `repack_trial`. Each trial builds one ZIP in memory and reopens it. It checks the mimetype header, entry order, compression methods, sizes and checksums. Every changed entry must decompress to the proposed bytes. All other entries must retain their compressed payloads. ZIP headers, timestamps, extra fields and comments can change. Signature or encryption declarations block this step.
- Check the applicable trial's `issue` even when `ok` is true. An empty issue and a populated digest indicate a successful round trip. No file is saved. These checks alone cannot certify EPUB 3.3 conformance.

### Candidate verification

After reviewing a successful archive trial, repeat the preview with the original `source_sha256` and a top-level `candidate_sha256` copied from `repack_trial.archive_sha256`. Keep all other inputs fixed, including the upgrade timestamp. Both digests must have 64 lowercase hexadecimal characters.

| Operation | Candidate verification |
| --- | --- |
| `upgrade.preview` | EPUB 2 upgrade with generated navigation |
| `metadata.preview`, `changes.preview` | EPUB 3 archive trials only |
| `repair.preview` | No archive trial. Use `changes.preview` for EPUB 3 repairs. |

EPUBKit checks the source, rebuilds the ZIP in memory and compares the candidate bytes by SHA-256. A match triggers a summary inspection of the reopened ZIP. This checks package and spine references, payload integrity and bounded document links. The result appears under `repack_trial.candidate_summary`. Asset batches also include this summary on the initial preview. Candidate inspection reuses payload checks from the archive trial. It parses the reopened package and text resources without inflating verified binary entries again.

- `STALE_SOURCE` or `STALE_CANDIDATE` stops verification. Review the current source and proposed changes again.
- `SOURCE_DIGEST_REQUIRED` or `INVALID_CANDIDATE_DIGEST` indicates an incomplete or malformed guard. `NO_REPACK_TRIAL` means the selected preview cannot produce a ZIP for this book.
- Signed or encrypted packages fail verification. A plain metadata or combined preview can still report a blocked trial in `repack_trial.issue`.

A match confirms the resulting bytes. It does not record approval, lock the source or certify conformance. Check the candidate's `document_issues` and `unresolved_links` even on success. Counts at the top level of an upgrade preview describe the original book.

### Candidate preparation

Use `candidate.prepare` when you need an initial candidate summary and already know the proposed destination. Supply `source`, `source_sha256`, `destination` and exactly one payload. For EPUB 2 reuse `upgrade`. For EPUB 3 use `changes` with at least one edit and an explicit `changes.modified` timestamp. Put single metadata edits in `changes.metadata`. Omit `candidate_sha256` for this first pass.

Choose a UTC timestamp such as `2026-03-01T10:11:12Z` once per revision. EPUB 3 edits update the publication-level `dcterms:modified` or insert it if missing. Refined values stay intact. Multiple publication timestamps or complex markup block the change. Ordinary `changes.preview` accepts the same timestamp with a source guard. Omitting it there preserves the old behavior.

The response includes `repack_trial.archive_sha256`, `repack_trial.candidate_summary` and `replayed: false`. Review the findings and keep the exact payload. For an independent replay use `destination.check` with both digests. A fresh preparation cannot verify a previously reviewed digest.

Preparation stays in memory. An explicit [staging request](#write-boundary) can retain the reviewed bytes across calls. An independent replay reopens the source and regenerates the candidate. A clean internal summary can still fail EPUBCheck. Only a separate check of the exact candidate bytes can establish external validation.

### Destination check

To check a proposed new path, change a guarded preview request to `"operation":"destination.check"` and add `destination`. Retain the exact source path, `source_sha256`, `candidate_sha256` and one original payload (`upgrade`, `change` or `changes`). Both destination operations check the path before loading the source and again after candidate inspection. A successful `destination.check` returns `replayed: true` and `repack_trial.candidate_summary`. Skip a separate digest replay when this check already covers it.

The destination must be an absolute path ending in `.epub` with a nonempty filename stem. The limit is 4,096 UTF-8 bytes and 128 components. Empty components, control characters, `.` and `..` are rejected. Each parent must exist as a directory without symlinks. Any existing destination, including a dangling symlink or the original book, blocks the request. Overwrite flags are unsupported.

Success means the path appeared unused during the check. It gives no guarantee of write permission, free space, durability or continued availability. The tool creates no files and returns `reserved: false`, `written: false` and `validated: false`. Inspect document issues and unresolved links separately.

### Upgrade preview

`upgrade.preview` joins the navigation and archive checks for EPUB 2. Supply the inspected OPF and generated navigation digests plus a proposed UTC modification time. The tool builds an in-memory candidate with package version `3.0`, a modification timestamp, a navigation manifest item and a cover marker where applicable. It keeps the NCX and original spine. It reopens the ZIP and compares the new navigation and package bytes.

The NCX and OPF must share a directory. The reserved path `epubkit-nav.xhtml` and ID `epubkit-nav` must be free. Conflicting cover declarations, unreadable documents, missing core metadata, signature or encryption declarations and stale inputs stop the trial.

For creators and contributors without IDs, the trial converts supported OPF roles (`aut`, `trl`, `own`, `bkp`) and sort names to [EPUB metadata refinements](https://www.w3.org/TR/epub-33/#sec-pkg-metadata). The same sort-name mapping applies to titles and publishers without IDs. When scanned XHTML contains an SVG element in the SVG namespace, the manifest reports `inline_svg: true`. Upgrade previews add `svg` to that item’s properties if missing, preserving other tokens. The trial maps declared identifier schemes to [identifier-type](https://www.w3.org/TR/epub-33/#sec-identifier-type) on the primary identifier or identifiers without IDs. It retains the scheme label and original value, without inferring or validating the identifier type. Publication dates keep `dc:date` without the legacy event marker. A paired date with only an OPF event attribute maps creation to `dcterms:created` and historical modification to `schema:dateModified`. Both retain the original value. The current revision uses a separate `dcterms:modified`. Review unmapped events. Compare `legacy_attributes`, `migrated_attributes` and `remaining_attributes`. Review `unresolved_links` even on success. A zero count cannot establish conformance. The candidate stays in memory with `written: false` and `validated: false`.

For two EPUB 2 cover IDs naming the same image with identical href and media type, inspection reports both declarations and analyzes the image once. To authorize removal, supply `source_sha256` and set `upgrade.merge_cover_id` to the inspected `duplicate_cover_id`. Missing or mismatched approval stops the trial with `COVER_REVIEW`. The upgrade trial can omit the first redundant declaration and manifest entry when both are simple empty elements with no extra attributes and no detected OPF dependency on the removed ID. The image stays in the archive. Other duplicate paths remain errors.

### Repair preview

The [repair request](SKILL.md#resource-repair-preview) uses a resource digest, zero-based byte offset and exact original text. The trial accepts stray paragraph end tags under the body and a missing paragraph end tag immediately before the body closes. When several paragraphs remain open at `</body>`, the mismatch includes `open_paragraphs` with their opening byte offsets. These locations require review. The entire result must parse. CSS previews can retarget one missing local URL to another manifest resource. They check the URL token before and after the edit. The agent determines whether the replacement is appropriate. Local XHTML and TOC targets share a document-scoped ID index. When a target is also edited, checks use the proposed document.

**Typed edits**. Use `repair.kind` or the same field on each entry in `changes.repairs`. Supply `source_sha256` and the original resource digest and byte offset. Values, blocks and image references can share one XHTML group. Keep untyped repairs separate on the same path.

| Kind | Exact original range | Replacement |
|---|---|---|
| `paragraph-end` | Empty range at a direct child paragraph or block inside a paragraph, or an exact stray `</p>` under the body or at the split paragraph’s former end | Insert or remove only `</p>`. Group all dependent boundaries in byte order. The result must parse without nested paragraphs. |
| `image-style` | Whole percentage width attribute on an image with no existing inline style | Preserve the integer percentage as CSS, e.g. `width="100%"` becomes `style="width:100%"`. |
| `close` | Empty `before` at a mismatch with `can_close: true` | Insert exactly the expected closing tag before its parent closes. Group all independent closings in offset order. Every reported mismatch must be closable. The result must parse. |
| `font` | Exact URL value in a simple top-level `@font-face` source descriptor | Redirect to a local font of the same format, preserving quotes and fallback sources. The destination must pass header checks. |
| `href` | Full raw value of an existing XHTML `a` or `area` href | Point to a local XHTML document or a unique fragment. A bare `www.` address without a matching archive entry can also receive the exact `https://` prefix. No network request is made. |
| `attr-class`, `attr-title`, `attr-alt` | Whole unprefixed attribute including quotes, excluding leading whitespace. For insertion use empty `before` just after the opening tag name. | Plain value, escaped on output. Empty `after` removes the attribute. Only images accept `attr-alt`. Use `alt` to set an existing alt value to an empty string. |
| `container` | Local tag name in both opening and closing tags, excluding the namespace prefix | Choose `div`, `section`, `article`, `aside` or `blockquote` for both. Attributes, namespace and descendants remain intact. |
| `table-style` | Complete unprefixed `cellspacing="0"` on a table or `width="35%"` on a td/th, with no existing inline style | `border-spacing:0` or the matching `width:35%`. Supports whole percentages from 1 to 100 and either quote style. Review the CSS cascade. |
| `doctype` | Entire recognized XHTML declaration | `<!DOCTYPE html>` |
| `entity` | Literal `&nbsp;` in an XHTML text node | `&#160;` |
| `drop-stylesheet` | Self-closing XHTML head link with only `rel="stylesheet"`, `href` and optional `type` | Empty string. Removes this link only. |
| `stylesheet` | Raw `href` value of an XHTML stylesheet link | Relative path to a manifest CSS resource |
| `block` | One unprefixed, attribute-free `p` or `h1`–`h6` containing only text | One block of the same supported form. XML-escape its text. Empty `after` removes it. |
| `image` | Entire raw `img src` value, excluding quotes | A relative path to a manifest JPEG, PNG, GIF or WebP. The image bytes and manifest stay intact. |
| `declaration` | One complete declaration in a standalone stylesheet, excluding the final semicolon | A simple ASCII property and value such as `margin: 1em 0`. Functions, quotes, comments, custom properties and nested rules are outside this edit. |

For a block insertion, use an empty `before` at a child start tag or at the parent closing tag. Supported parents are XHTML `body`, `div`, `section`, `article`, `aside` and `blockquote` with XHTML as the default namespace. The agent reviews heading hierarchy, accessibility, selectors and CSS semantics.

**XHTML values**. Supply `source_sha256`, the resource digest from `resource.read` as `repair_sha256`, and the original byte offset. Set `kind` to `text` for one complete XML text node, `alt` for an existing image alt attribute or `title` for an existing title attribute. An empty paired XHTML title accepts text at the closing tag. Use the exact source spelling for `before`, excluding attribute quotes. Blood escapes plain `after` text and checks the resulting spans after parsing. Text must be nonblank. Scripts, styles, comments, CDATA and foreign namespaces are excluded. Omit `kind` for paragraph wrapper, tag mismatch, NCX and CSS URL repairs.

**Paragraph wrappers**. A full report can include up to 16 `paragraph_pairs` per document. Each identifies an unprefixed paragraph directly under a body or div that contains a recognized block element. The two offsets point to the tag names. Submit adjacent edits at `opening` and `closing`, each replacing `p` with the same agent-selected `div`, `section`, `aside` or `blockquote`. The trial preserves attributes and children. Review paragraph semantics and CSS selectors before choosing this change. Nested or malformed paragraphs require separate review.

**NCX identity**. For a mismatched `dtb:uid` in the spine NCX, `uid_span` gives the original content attribute value as a half-open byte range, excluding quotes. Supply the entire original XML spelling as `before` and the trimmed, decoded OPF primary identifier as `after`. The tool escapes the new attribute and verifies its decoded value after reparsing. It rejects ambiguous UID declarations, other identifiers and edits outside that span.

**NCX play order**. Each eligible spine NCX link exposes `order_span` as a half-open byte range. Every navPoint needs a decimal order and one local target. Page targets and other navigation targets require manual review. Supply the changed values with the agent’s chosen playback order. The preview checks the final sequence for positive, contiguous numbers and a one-to-one mapping between numbers and distinct XML-decoded targets. It preserves tree order and labels. UID changes require a separate preview.

Use `repair` for one edit or `repairs` for up to 32 edits within the request size limit. Offsets refer to the original bytes. Edits must be ordered within each resource and cannot overlap. Each affected document is checked once before and once after all its edits. Any failure rejects the whole plan. One edit returns a single preview. Larger plans return `results` grouped by archive order with the same final digest on each edit to a given resource. No file is written or repacked. It cannot certify rendering, CSS grammar or EPUB conformance. A relative path beginning with `www.` (ASCII case-insensitive) that is absent from the manifest gets `possible_web_url`. It stays unresolved until reviewed.

### Combined preview

`changes.preview` requires at least one change. The limit of 32 ordinary entries covers metadata, flat repairs, package edits, assets and one optional TOC replacement. Grouped repairs have a separate allowance. Omit unused arrays. Metadata indices must strictly increase. All guards refer to the original source. The tool builds one proposed OPF, parses it once and returns the verified metadata edits and digests for the OPF and repaired resources. A failed guard or invalid proposal rejects the whole batch. A repairs-only request retains the original OPF digest unless `changes.modified` updates it.

For repeated edits to a file, use `changes.repair_groups` in place of `changes.repairs`. Each group carries one unique manifest path and a shared resource digest. Provide the top-level `source_sha256` guard. Use up to 256 groups, 1–128 edits per group and 1,024 edits total within the 128 KiB request limit. Keep offsets increasing and non-overlapping within each file. Omit `kind` for NCX ordering. Include all dependent order fixes in one group. The preview returns flat per-edit results. Candidate operations omit per-edit digests and reuse verified replacement bytes during analysis. A combined plan saves intermediate writes and repeated ZIP rebuilds. It retains all replacements in memory until verification, so peak memory can increase. If a batch exceeds the edit budget, split it at independent document boundaries and refresh the source digest and offsets after each stage.

```json
{"repair_groups":[{"path":"OPS/chapter.xhtml","repair_sha256":"<resource digest>","edits":[{"kind":"text","offset":120,"before":"","after":"Chapter 1"},{"kind":"table-style","offset":420,"before":"width=\"35%\"","after":"width:35%"}]}]}
```

For EPUB 3, the [archive trial](#in-memory-checks) includes each repaired resource once, even when several edits target it. The limit for retained resource replacements is 16 MiB total, plus up to 4 MiB for the OPF. A trial issue leaves the archive digest empty. A passing trial only verifies the proposed ZIP and selected changes. Unrelated documents may still have errors. EPUB 2 returns no combined archive trial. Run `upgrade.preview` separately.

### Package structure

Use `changes.package_edits` on EPUB 3 with `source_sha256`. Each object uses the repair fields. Set `path` to the inspected `opf` and `repair_sha256` to `opf_sha256`. Supply exact original bytes and ascending offsets. The package is rebuilt once with any metadata and manifest edits, then parsed again.

| Kind | Original range | Replacement |
|---|---|---|
| `linear` | Existing spine itemref linear value without quotes | `yes` or `no` |
| `drop-properties` | Whole spine itemref properties attribute including quotes | Empty string. Check every token before removing the attribute. |
| `empty-tours` | Entire attribute-free OPF tours element with no children and only whitespace | Empty string |

### Navigation editing

Send a `changes.toc` object for an EPUB 3 manifest item marked `nav`. Supply `source_sha256` and the navigation resource digest. Provide the complete ordered list of up to 512 entries within the 128 KiB request limit. Combine it with metadata, package edits or repairs to other documents. Keep asset operations and renames separate. Hrefs resolve from the navigation document. Levels start at 1 and can increase by one up to 29.

```json
{"toc":{"path":"OPS/nav.xhtml","repair_sha256":"<resource digest>","entries":[{"level":1,"label":"Chapter","href":"Text/one.xhtml"},{"level":2,"label":"Notes","href":"Text/one.xhtml#notes"}]}}
```

This replaces the contents of the single top-level TOC list. It keeps the list wrapper, headings, landmarks and other navigation sections. Review the old list for custom markup before rebuilding. Discarding IDs, skipping levels and targeting missing or ambiguous fragments fail the preview. The spine and legacy NCX remain unchanged.

### Resource renaming

For EPUB 3, send a standalone batch of 1–32 entries in `changes.renames` with the top-level `source_sha256`. Use the decoded manifest path and a filename. Omit `directory` to stay in place, supply an archive-root-relative directory to move, or use an empty string for the archive root. Keep the extension. Use ASCII letters, digits, dots, underscores and hyphens. Leading dots, existing targets and duplicate paths are rejected.

```json
{"renames":[{"path":"OPS/Text/part one.xhtml","name":"part-one.xhtml","directory":"Text"},{"path":"OPS/Styles/part one.css","name":"part-one.css"}]}
```

Moving a document rebases its outgoing links. The tool updates package hrefs and indexed XHTML, NCX, SVG and stylesheet links while preserving fragments and manifest IDs. The candidate is scanned for references to retired paths. Ambiguous references, including affected inline CSS without a source span, require review. Include `changes.modified` when preparing a candidate. Reinspect before the next batch.

### Asset management

Use `changes.preview` with an EPUB 3 source and its `source_sha256`. Each entry in `changes.assets` identifies one manifest item by `id`, OPF-relative `href` and `media_type`.

| Action | Required input | Candidate effect |
|---|---|---|
| `add` | Fresh ID and path, absolute local `file` and its `sha256` | Appends a manifest item and a deflated ZIP entry |
| `replace` | Exact manifest identity, absolute local `file` and its `sha256` | Replaces bytes in place, keeping the manifest and compression method |
| `remove` | Exact manifest identity only | Removes a simple self-closing manifest item and its ZIP entry after reference checks |

New IDs start with an ASCII letter or underscore. Use ASCII letters, digits, underscores, dots and hyphens, with slash-separated directories for new paths. Supported types are `image/jpeg`, `image/png`, `text/css`, `font/ttf`, `font/otf`, `font/woff` and `font/woff2`. Existing `application/x-font-ttf` entries also support replacement and removal. Header checks do not certify decoding or font validity. Changed CSS must parse within the scanner limits and its detected links must resolve locally.

Asset files share the 16 MiB edit budget. The tool reads bounded regular files without following a final symlink. Each replay checks the file digests again. Use each asset path once. Redirect references from other files in the same batch. Asset changes always return a reopened candidate summary on success.

Removal rejects protected entries, detected dependencies, incomplete document scans and unresolved links. OPF checks distinguish ID references and URI targets from ordinary text such as `xml:lang`. Ambiguous SVG targets, unrecognized XHTML source attributes and unsupported NCX targets block removal for review. Unrelated `possible_web_url` findings remain visible. A web-looking target that resolves to the removed path blocks removal. Static checks cannot establish the absence of all dynamic or unsupported references. Review the book before authorizing any deletion.

### Limits

- One UTF-8 JSON request up to 128 KiB including whitespace.
- Each completed request returns one newline-terminated JSON response. Operation errors set `ok` to `false`. A reported stdout write failure exits with status 1. Always check for a complete response before interpreting the result.

- ZIP input up to 128 MiB, 10,000 entries, 64 MiB per expanded entry and 512 MiB expanded in total.
- One rendition with a UTF-8 container and OPF, each up to 4 MiB. Up to 64 nested elements, 128 attributes per tag, 128 active namespace bindings and 256 KiB per XML token.
- OPF versions `2.0` and `3.0`, up to 10,000 manifest items and 10,000 spine references. Paths and hrefs up to 4,096 bytes.
- Up to 4,096 metadata fields. XHTML, NCX, SVG and CSS analysis uses up to 4 MiB per file and 16 MiB total in archive order. IDs, links and headings share a budget of 30,000 records per file and 100,000 per book. Exceeding a content budget reports `CONTENT_LIMIT` for the affected file.
- Unsupported cases include mimetype data descriptors, DTDs other than a simple HTML doctype or the recognized XHTML 1.0 Strict, XHTML 1.1 and NCX 2005-1 public declarations, `xml:base`, remote resources and manifest URLs with queries or fragments.

XML offsets count bytes from the beginning of each original resource, including any leading UTF-8 BOM. An XML declaration must start at byte zero or immediately after that BOM. The reader rejects reserved `xml` processing instruction targets elsewhere and accepts only XML whitespace in text outside the root element.

The XML reader checks selected structure and references. It does not validate all XML rules, verify note semantics, assess rendering or establish EPUB conformance. Use official [EPUBCheck](https://github.com/w3c/epubcheck/releases/latest) separately for conformance checks.

## Internal boundaries

Blood discovers nested sources in one `epubkit` namespace. Keep `package.blood` and `package.lock` at the root and run commands from there.

| Directory | Responsibility |
| --- | --- |
| [src/agent](src/agent) | Standard streams, request routing, inspection and queries |
| [src/publication](src/publication) | ZIP safety, package loading, archive paths and manifest indexes |
| [src/analysis](src/analysis) | XML, CSS, binary headers, link resolution and review findings |
| [src/editing](src/editing) | Guarded edit plans, value checks, structural sites and assets |
| [src/candidate](src/candidate) | Migration, navigation, repacking, staging, validation and safe save-as |
| `tests/` (source checkout) | Synthetic fixtures and native regression tests |

## Write boundary

### Save a new file

1. Inspect the source with `fingerprint_source: true`. Choose a new absolute destination in a trusted local directory. Run `candidate.prepare` with the exact `upgrade` or timestamped `changes` plan and review its summary.
2. Keep that request, add `candidate_sha256` from `repack_trial.archive_sha256` and change the operation to `candidate.save`. An optional `candidate.stage` with the same fields retains a private working copy for inspection or further editing. The stage is unvalidated. `written` refers only to the destination.
3. Require `ok`, `written`, `validated`, `output_verified` and `directory_synced` to be true and `staged` to be false. Keep the two SHA-256 values with the result.

The tool derives a hidden sibling name from both digests and both paths. It exclusively creates a mode-0600 file or locks and checks an existing stage. Each save replays the plan, compares the locked file to the replayed bytes in 256 KiB blocks, checks the installed validator version and runs EPUBCheck with `--failonwarnings` and a 120-second limit. No request can select an executable or supply a validation result. The validator must exit successfully. On rejection use an explicit stage to inspect EPUBCheck diagnostics. A failed save attempts to remove its own newly created stage and preserves a pre-existing stage.

After validation the tool rechecks the input digests, candidate file identity, bytes and destination. It creates the destination with a hard link, checks its digest, removes the stage name and synchronizes the directory. A conflicting name fails without replacement. Filesystems without hard links cannot complete a save. Use a directory controlled by the user. Locks are advisory and filesystem checks cannot exclude hostile concurrent modification of directory components.

### Recover an interrupted request

Send `candidate.status` with the original `source`, `destination`, `source_sha256` and `candidate_sha256` only. It reports `matching`, `absent`, `different` or `unavailable` for each path. Status hashes each regular file in 256 KiB blocks and checks its identity and metadata again after reading. A match establishes current bytes only. Status does not attest to an earlier validation.

- Matching destination: preserve it. Check the output independently if the save response was lost. If both names survived the commit, use `candidate.discard` with the status fields to remove only the matching stage. Cleanup checks the locked file descriptor. It rejects extra hard links unless the sole other link is the requested destination.
- Absent destination and matching stage: repeat the reviewed save. Validation runs again.
- Interrupted stage write: use `candidate.recover` with the full guarded save payload. It only appends missing bytes to a private, locked, exact prefix of the replayed candidate. On success, `recovered_bytes` reports the number appended, including zero for an already complete stage. A different prefix stops recovery. Save separately after recovery.
- Changed input, unexpected destination or conflicting stage: stop and inspect. Never overwrite, truncate or remove an unrelated file. A post-link failure can return `ok: false` with `written: true`. Check status before taking any action.

## Verification

From the development checkout, run `blood --frozen test --engine native`, `blood --frozen check` and `blood --frozen lint`. Automated tests use synthetic data. Follow the local two-book regression rotation in AGENTS.md. Exercise the process separately with a JSON request over stdin.

Build the local skill archive from a reviewed commit with `git archive --format=zip --prefix=epubkit/ -o epubkit.zip HEAD -- LICENSE README.md SKILL.md package.blood package.lock src`. Verify the extracted files against the commit and repeat discovery from the extracted directory. Tests and contributor instructions stay in the checkout.
