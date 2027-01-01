# Plan an EPUB 3 edit

Use the original resource paths, byte offsets and digests throughout one plan. Replace placeholders with inspected values.

## Metadata preview

Use the package view to select a zero-based metadata index. Preview a replacement for one plain-text title, creator, contributor, publisher, date, description, subject or rights field. The request must match the inspected OPF SHA-256, metadata index, field name and original value. Supply the original text as `before` or its UTF-8 SHA-256 as `before_sha256`. The package view returns these digests in metadata order as `field_sha256`. Fields containing markup or CDATA are excluded.

The tool escapes the replacement, splices it into the original OPF bytes in memory and parses the proposed package again relative to its original directory. It verifies the new value and returns the proposed OPF SHA-256. The rest of the archive undergoes integrity checks without another chapter analysis. A preview on an EPUB 2 package does not convert it to EPUB 3.

```json
{
  "operation": "metadata.preview",
  "source": "/absolute/path/book.epub",
  "source_sha256": "<source digest>",
  "change": {
    "opf_sha256": "<OPF digest>",
    "index": 0,
    "name": "title",
    "before": "Old title",
    "after": "New title"
  }
}
```

Show the original and proposed values. Reinspect on a stale digest or a mismatched field.

## Combined preview

Use `changes.preview` for 1–32 entries across metadata, catalog additions, cover selection, flat repairs, package edits, renames, assets and an optional TOC replacement. Renames form a separate batch. Grouped repairs can stand alone and have separate limits. Sort metadata by increasing index. A failed guard rejects the batch. The OPF digest stays unchanged for repairs alone unless you supply `changes.modified`.

## Catalog and covers

For EPUB 3, include `source_sha256` and the inspected OPF digest. Count each ordered index, addition and cover selection toward the 32-change limit. Keep assets and renames in separate plans.

```json
{
  "operation": "changes.preview",
  "source": "/books/novel.epub",
  "source_sha256": "<source digest>",
  "changes": {
    "modified": "2027-01-01T10:00:00Z",
    "catalog": {
      "opf_sha256": "<OPF digest>",
      "cover_id": "jacket",
      "add": [
        {"name": "contributor", "id": "translator1", "role": "trl", "value": "Lin"},
        {"name": "identifier", "value": "urn:isbn:9780000000002"}
      ]
    }
  }
}
```

- `order` lists two or more distinct zero-based metadata indices of the same kind (`creator`, `contributor` or `subject`). For example, `[5, 2]` places field 5 in slot 2 and field 2 in slot 5. Whole elements move with their attributes and IDs. Refinements keep their targets. Keep replacements and removals in a separate plan. Packages with `display-seq` require manual review.
- `cover_id` selects an existing JPEG or PNG manifest ID. Inspect the header and actual artwork first. EPUBKit adds missing `cover-image` and legacy `meta name="cover"` markers without changing the image. Omit the selection if both already match. Conflicting IDs or repeated declarations need manual review.
- `add` appends Dublin Core fields in order. Supported names include all replacement fields plus `identifier` and `language`. Only one publication date is allowed. Check ISBN, language, date and edition against the book. Added identifiers leave the primary ID intact. Optional IDs must be unique. For a creator or contributor with an ID, use `aut`, `trl`, `edt` or `ill` to append a role refinement.
- For an EPUB 3 catalog addition only, set `preserve_font` to the exact archive path of a single Adobe-obfuscated `font/ttf` file, such as `fonts/body.ttf`. Confirm the declaration and font path first. Only the supported single-reference XML structure qualifies. The font, declaration and primary ID stay unchanged. EPUBCheck skips the protected font contents. Stop on `ENCRYPTION_REVIEW`.
- To remove an optional plain field, use `changes.metadata` with its original index, name, OPF digest, before guard, `"remove": true` and `"after": ""`. Only attribute-free paired elements among the replacement fields except title qualify. Index all edits against the original, even after removals. Check for lost attribution or rights before approval.

## Grouped repairs

Use `changes.repair_groups` in place of `changes.repairs`. Each group shares one manifest path and digest. Supply `source_sha256`. Keep edits sorted by original byte offset, without overlaps. Keep dependent NCX order fixes together.

Use at most 256 groups, 1–128 edits per group and 1,024 edits total within 128 KiB. Split only at independent document boundaries. Reinspect each new input before continuing.

Collect [repair evidence](inspection.md#repair-evidence) from `documents` or `full`. Use `legacy_doctype` directly for a declaration. For other spans, read from `start` with the original resource digest. Request 4–16,384 bytes per page, follow `next_offset` as needed and copy only bytes in `[start, end)` into `before`. For an empty paired title, inspect the surrounding markup and use an empty `before`.

```json
{
  "operation": "changes.preview",
  "source": "/books/sample.epub",
  "source_sha256": "<source digest>",
  "changes": {
    "repair_groups": [
      {
        "path": "OPS/chapter.xhtml",
        "repair_sha256": "<resource digest>",
        "edits": [
          {
            "kind": "text",
            "offset": 120,
            "before": "",
            "after": "Chapter 1"
          },
          {
            "kind": "table-style",
            "offset": 420,
            "before": "width=\"35%\"",
            "after": "width:35%"
          }
        ]
      }
    ]
  }
}
```

For EPUB 3, the [archive trial](save.md#in-memory-checks) includes each repaired resource once, even when several edits target it. The limit for retained resource replacements is 16 MiB total, plus up to 4 MiB for the OPF. A trial issue leaves the archive digest empty. A passing trial only verifies the proposed ZIP and selected changes. Unrelated documents may still have errors. For EPUB 2, `changes.preview` checks edits only. Use [grouped upgrade repairs](upgrade.md#grouped-repairs) to include supported edits in the archive trial.

## Package structure

Use `changes.package_edits` on EPUB 3 with `source_sha256`. Each object uses the repair fields. Set `path` to the inspected `opf` and `repair_sha256` to `opf_sha256`. Supply exact original bytes and ascending offsets. The package is rebuilt once with any metadata and manifest edits, then parsed again.

| Kind | Original range | Replacement |
|---|---|---|
| `linear` | Existing spine itemref linear value without quotes | `yes` or `no` |
| `drop-properties` | Whole spine itemref properties attribute including quotes | Empty string. Check every token before removing the attribute. |
| `empty-tours` | Entire attribute-free OPF tours element with no children and only whitespace | Empty string |

Check reachability before changing `linear`. Preserve mixed property lists and populated tours for review.

## Navigation editing

Send a `changes.toc` object for an EPUB 3 manifest item marked `nav`. Supply `source_sha256` and the navigation resource digest. Provide the complete ordered list of up to 512 entries within the 128 KiB request limit. Combine it with metadata, package edits or repairs to other documents. Keep asset operations and renames separate. Hrefs resolve from the navigation document. Levels start at 1 and can increase by one up to 29.

```json
{
  "operation": "changes.preview",
  "source": "/books/sample.epub",
  "source_sha256": "<source digest>",
  "changes": {
    "toc": {
      "path": "OPS/nav.xhtml",
      "repair_sha256": "<resource digest>",
      "entries": [
        {
          "level": 1,
          "label": "Chapter",
          "href": "Text/one.xhtml"
        },
        {
          "level": 2,
          "label": "Notes",
          "href": "Text/one.xhtml#notes"
        }
      ]
    }
  }
}
```

This replaces the contents of the single top-level TOC list. It keeps the list wrapper, headings, landmarks and other navigation sections. Review the old list for custom markup before rebuilding. Discarding `id` or `xml:id` anchors, skipping levels and targeting missing or ambiguous fragments fail the preview. The spine and legacy NCX remain unchanged.

## Resource renaming

For EPUB 3, send a standalone batch of 1–32 entries in `changes.renames` with the top-level `source_sha256`. Use the decoded manifest path and a filename. Omit `directory` to stay in place, supply an archive-root-relative directory to move, or use an empty string for the archive root. Keep the extension. The OPF, `mimetype` and `META-INF/` entries are protected even if listed in the manifest. Use ASCII letters, digits, dots, underscores and hyphens. Leading dots, existing targets and duplicate paths are rejected.

```json
{
  "operation": "changes.preview",
  "source": "/books/sample.epub",
  "source_sha256": "<source digest>",
  "changes": {
    "renames": [
      {
        "path": "OPS/Text/part one.xhtml",
        "name": "part-one.xhtml",
        "directory": "Text"
      },
      {
        "path": "OPS/Styles/part one.css",
        "name": "part-one.css"
      }
    ]
  }
}
```

Moving a document rebases its outgoing links. The tool updates package hrefs and indexed XHTML, NCX, SVG and stylesheet links while preserving fragments and manifest IDs. The candidate is scanned for references to retired paths. Ambiguous references, including affected inline CSS without a source span, require review. Include `changes.modified` when preparing a candidate. Reinspect before the next batch.

## Asset management

Use `changes.preview` with an EPUB 3 source and its `source_sha256`. Each entry in `changes.assets` identifies one manifest item by `id`, OPF-relative `href` and `media_type`.

| Action | Required input | Candidate effect |
|---|---|---|
| `add` | Fresh ID and path, absolute local `file` and its `sha256` | Appends a manifest item and a deflated ZIP entry |
| `replace` | Exact manifest identity, absolute local `file` and its `sha256` | Replaces bytes in place, keeping the manifest and compression method |
| `remove` | Exact manifest identity only | Removes a simple self-closing manifest item and its ZIP entry after reference checks |

Choose authorized local files and check image and font rights. Hash each input independently. For a single CSS font redirect, use the [font repair](repairs.md#typed-edits) and check glyph coverage and fallback order.

```json
{
  "operation": "changes.preview",
  "source": "/absolute/path/book.epub",
  "source_sha256": "<source digest>",
  "changes": {
    "assets": [
      {
        "action": "add",
        "id": "chapter-art",
        "href": "Images/chapter.png",
        "media_type": "image/png",
        "file": "/absolute/path/chapter.png",
        "sha256": "<file digest>"
      }
    ]
  }
}
```

New IDs start with an ASCII letter or underscore. Use ASCII letters, digits, underscores, dots and hyphens, with slash-separated directories for new paths. Supported types are `image/jpeg`, `image/png`, `text/css`, `font/ttf`, `font/otf`, `font/woff` and `font/woff2`. Existing `application/x-font-ttf` entries also support replacement and removal. Header checks do not certify decoding or font validity. Changed CSS must parse within the scanner limits and its detected links must resolve locally. For each recognized `@font-face` source, the declared font type must match the target file header.

Asset files share the 16 MiB edit budget. The tool reads bounded regular files without following a final symlink. Each replay checks the file digests again. Use each asset path once. Redirect references from other files in the same batch.

Removal rejects protected entries, detected dependencies, incomplete scans and unresolved links except unrelated `possible_web_url` findings. OPF checks distinguish ID references and URI targets from ordinary text such as `xml:lang`. Ambiguous SVG targets, unrecognized XHTML source attributes and unsupported NCX targets block removal for review. A web-looking target that resolves to the removed path blocks removal. Static checks cannot establish the absence of all dynamic or unsupported references. Review the book before authorizing any deletion.

On `ASSET_REFERENCED`, locate remaining links. On `ASSET_REVIEW`, resolve ambiguous references and incomplete scans. On `STALE_ASSET`, reassess the file before refreshing its digest.
