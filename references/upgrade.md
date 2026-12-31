# Preview an EPUB 2 upgrade

Use the summary or full view first. Check for version `2.0` and a successful navigation trial. Copy `opf_sha256` and `navigation_trial.xhtml_sha256` into the fields below. Choose a proposed UTC timestamp in whole seconds.

```json
{
  "operation": "upgrade.preview",
  "source": "/absolute/path/book.epub",
  "source_sha256": "<source digest>",
  "upgrade": {
    "opf_sha256": "<OPF digest>",
    "navigation_sha256": "<navigation digest>",
    "modified": "2026-12-28T00:00:00Z"
  }
}
```

To choose the generated XHTML title, set top-level `navigation_title` on EPUB 2 inspection and repeat it on every request carrying `upgrade`. Use nonblank single-line XML text up to 256 UTF-8 bytes. The default is `Contents`. Changing the title requires a fresh navigation digest. NCX labels stay intact.

`upgrade.preview` joins the navigation and archive checks for EPUB 2. Supply the inspected OPF and generated navigation digests plus a proposed UTC modification time. The tool builds an in-memory candidate with package version `3.0`, a modification timestamp, a navigation manifest item and a cover marker where applicable. It keeps the NCX and original spine. It reopens the ZIP and compares the new navigation and package bytes.

The NCX and OPF must share a directory. The reserved path `epubkit-nav.xhtml` and ID `epubkit-nav` must be free. Conflicting cover declarations, unreadable documents, missing core metadata, signature or encryption declarations and stale inputs stop the trial.

## Grouped repairs

To review an upgrade and selected repairs together, set `source_sha256` and add [repair groups](changes.md#grouped-repairs) inside `upgrade`. Use the original EPUB 2 paths, digests and byte offsets. Keep the inspected navigation digest. The same group and request limits apply. Replacements share a 16 MiB budget.

| Resource | Accepted edits |
| --- | --- |
| XHTML | `doctype`, `text`, `entity`, `stylesheet`, `drop-stylesheet`, `image`, `table-style`, `image-style`, `list-wrap` |
| Standalone CSS | `font`, `drop-missing-font` or untyped URL repairs |
| Primary NCX | Untyped [UID and play-order corrections](repairs.md#ncx), separately or together in one group |

For a declaration, use the full report’s `legacy_doctype_span.start`, exact `legacy_doctype` and document `repair_sha256`. Set `after` to `<!DOCTYPE html>`. Include a title only when its wording is supported by the book. Leave ambiguous entries unchanged.

An invalid edit rejects the whole plan. Keep every group unchanged for [replay and save](save.md#candidate-verification).

## Empty publisher

If the original `dc:publisher` contains only XML whitespace, inspect the OPF before proposing removal. Set `upgrade.drop_empty_publisher` to its zero-based index in `metadata` and supply `source_sha256`. The OPF digest must match. Only a paired, attribute-free publisher with no child markup qualifies. A different field, nonblank content, comments or a stale index stop the preview. Omit the option to preserve the field.

## Metadata mapping

| Source | Proposed EPUB 3 metadata |
| --- | --- |
| Creator or contributor without an ID | Convert supported roles (`aut`, `trl`, `own`, `bkp`) and sort names to [refinements](https://www.w3.org/TR/epub-33/#sec-pkg-metadata). |
| Title or publisher without an ID | Convert sort names to refinements. |
| Primary identifier or identifier without an ID | Map declared schemes to [identifier-type](https://www.w3.org/TR/epub-33/#sec-identifier-type). Preserve the scheme and value without inferring the type. |
| Publication date | Keep `dc:date` and remove the legacy event marker. |
| Paired date with only an OPF event attribute | Map creation to `dcterms:created` and historical modification to `schema:dateModified`. Keep the original value. |

Use a separate `dcterms:modified` for this revision. Review unmapped events. For `inline_svg: true`, the trial adds the missing `svg` property without removing other tokens.

## Duplicate covers

For two EPUB 2 cover IDs naming the same image with identical href and media type, inspection reports both declarations and analyzes the image once. To authorize removal, supply `source_sha256` and set `upgrade.merge_cover_id` to the inspected `duplicate_cover_id`. Missing or mismatched approval stops the trial with `COVER_REVIEW`. The upgrade trial can omit the first redundant declaration and manifest entry when both are simple empty elements with no extra attributes and no detected OPF dependency on the removed ID. The image stays in the archive. Other duplicate paths remain errors.

## Review

Compare `legacy_attributes`, `migrated_attributes` and `remaining_attributes`. Report unresolved links, preserved entry count, cover status and any merged ID.

Top-level `unresolved_links` and [`link_issue_counts`](inspection.md#inspection-views) describe the source. Compare them with `repack_trial.candidate_summary` on the first successful preview. Recheck locations in the relevant version before proposing a change. Leave unsupported schemes and missing font references for review.
