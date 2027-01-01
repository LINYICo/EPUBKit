# Repair a resource

Use `resource.read` to confirm the exact original bytes. Copy its `sha256` into `repair_sha256`. Offsets count UTF-8 bytes from the start of the uncompressed resource. Replace the sample offset and digests below.

```json
{
  "operation": "repair.preview",
  "source": "/absolute/path/book.epub",
  "source_sha256": "<source digest>",
  "repair": {
    "path": "OPS/style.css",
    "repair_sha256": "<resource digest>",
    "offset": 123,
    "before": "missing.jpg",
    "after": "cover.jpg"
  }
}
```

Use `repair` for one edit or `repairs` for 1–32 edits. Sort non-overlapping edits by original offset within each resource. Each file must pass as a whole. Multiple edits return `results` in archive order with the same final digest per resource. Use [changes.preview](changes.md#combined-preview) for an EPUB 3 archive trial.

## Typed edits

Use `repair.kind` or the same field on each entry in `changes.repairs`. Supply `source_sha256` and the original resource digest and byte offset. Values, blocks and image references can share one XHTML group. Keep untyped repairs separate on the same path.

| Kind | Exact original range | Replacement |
|---|---|---|
| `paragraph-end` | Empty range at a direct child paragraph or block inside a paragraph, or an exact stray `</p>` under the body or at the split paragraph’s former end | Insert or remove only `</p>`. Group all dependent boundaries in byte order. The result must parse without nested paragraphs. |
| `image-style` | Whole percentage width attribute on an image with no existing inline style | Preserve the integer percentage as CSS, e.g. `width="100%"` becomes `style="width:100%"`. |
| `close` | Empty `before` at a mismatch with `can_close: true` | Insert exactly the expected closing tag before its parent closes. Group all independent closings in offset order. Every reported mismatch must be closable. The result must parse. |
| `list-wrap` | Both boundaries of one [list run](#list-items) | Insert a matching pair of plain list tags. |
| `drop-missing-font` | Entire simple top-level `@font-face` with one missing local URL and no fallback | Empty string. Check [font fallback](#links-and-styles) first. |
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

**XHTML values**. Supply `source_sha256`, the resource digest from `resource.read` as `repair_sha256`, and the original byte offset. Set `kind` to `text` for one complete XML text node, `alt` for an existing image alt attribute or `title` for an existing title attribute. An empty paired XHTML title accepts text at the closing tag. Use the exact source spelling for `before`, excluding attribute quotes. Blood escapes plain `after` text and checks the resulting spans after parsing. Text must be nonblank. Scripts, styles, comments, CDATA and foreign namespaces are excluded. Omit `kind` for paired paragraph wrappers, simple paragraph fixes, NCX values and standalone CSS URL repairs.

## Paragraphs and closing tags

**Paragraph wrappers**. The `documents` and `full` views expose up to 16 `paragraph_pairs` per document. Each identifies an unprefixed paragraph directly under a body or div that contains a recognized block element. The two offsets point to the tag names. Submit adjacent edits at `opening` and `closing`, each replacing `p` with the same agent-selected `div`, `section`, `aside` or `blockquote`. The trial preserves attributes and children. Review paragraph semantics and CSS selectors before choosing this change. Nested or malformed paragraphs require separate review.

- When `mismatch.can_close` is true, inspect the parent and opening tag. Group only `close` edits at the reported offsets, including every `additional_mismatches` entry, with empty `before` and the closing tag for `mismatch.expected`. Leave ambiguous nesting for review.

- For an unexpected end of file (`mismatch.found` is empty), read from `mismatch.opening_offset` and review the truncated structure. Avoid guessing missing markup.
- For `nested_paragraph`, check the first pair and the document’s `paragraph_boundaries`. Match every child to its own outer paragraph. Confirm each closing tag before removing it. An absent `closing_offset` can also mean scanning stopped early.
- If a mismatch includes `open_paragraphs` or a preview returns `NESTED_PARAGRAPH_REVIEW`, inspect the opening byte offsets with `resource.read`. When the boundaries are clear, use a separate `paragraph-end` group to insert `</p>` before a child paragraph or container and remove any redundant closing tag. Reinspect the result. Leave ambiguous nesting unchanged.
- For a single missing XHTML end tag, insert `</p>` before `</body>` when the expected tag is `p`. Remove a stray `</p>` when the expected tag is `body`. Use an empty string on the missing side.

## List items

Choose `ul` or `ol` from the book’s intended sequence. Inspect each group in `documents[].list_runs` and its surrounding text. Supply the source and document digests. In a separate [repair group](changes.md#grouped-repairs) for the document, send two `list-wrap` edits with empty `before` values.

| Offset | Unordered | Ordered |
| --- | --- | --- |
| `start` | `<ul>` | `<ol>` |
| `end` | `</ul>` | `</ol>` |

Only XML whitespace may separate items. Text, comments and other elements break a run. Keep both boundaries together and sort pairs by original offset. Attributes and child content stay intact. Review existing lists, navigation, namespace overrides and ambiguous nesting separately. Resolve invalid XML or nested paragraphs first and reinspect the new input. A finding without a reported run grants no insertion site.

## NCX

**NCX identity**. For a mismatched `dtb:uid` in the spine NCX, `uid_span` gives the original content attribute value as a half-open byte range, excluding quotes. Supply the entire original XML spelling as `before` and the trimmed, decoded OPF primary identifier as `after`. The tool escapes the new attribute and verifies its decoded value after reparsing. It rejects ambiguous UID declarations, other identifiers and edits outside that span.

**NCX play order**. Review `NCX_PLAY_ORDER_ZERO` even when there are no gaps. Each eligible spine NCX link exposes `order_span` as a half-open byte range and `order_value` as the original decimal string, including leading zeros. Every navPoint needs a decimal order and one local target. Page targets and other navigation targets require manual review. Supply the changed values with the agent’s chosen playback order. The preview checks the final sequence for positive, contiguous numbers and a one-to-one mapping between numbers and distinct XML-decoded targets. It preserves tree order and labels. To correct both in one batch, put the UID edit first, then the changed orders by ascending original byte offset. Use the same NCX digest throughout. Omit `kind` for all these edits.

## Links and styles

For a missing font, check rights, glyph coverage and fallback behavior. Prefer a verified replacement when available. Use `drop-missing-font` only after reviewing the effect on rendering. The exact `before` must match a simple rule such as `@font-face { font-family: book; src: url(lost.ttf); }`. Only a bare family name, one local URL and no additional descriptors are supported. Both the manifest and ZIP must lack the target. Other rules and font-family references remain intact.

- For a CSS URL, select a link with `kind: "url"` and omit `repair.kind`. Use the link with an offset in a standalone stylesheet. Choose a verified manifest target relative to the stylesheet. Use the exact URL text without quotes. A recognized font source requires a supported font target with a matching file header. When retiring a font, preserve its format. Do not fetch or silently rewrite `possible_web_url` links.

- Use `href` at `value_span.start` on an XHTML anchor or area. Confirm the intended destination before redirecting. A `possible_web_url` finding requires review before adding HTTPS. Check the reopened candidate for unresolved links.

Review selector scope before changing shared styles. Keep existing inline styles for manual review. Preserve prefixes, IDs and child content. Use a verified chapter label for an empty title.

## Failed previews

On `STALE_RESOURCE` or `RESOURCE_MISMATCH`, inspect again. On `PREVIEW_INVALID`, report that the proposed edits failed verification. Show the proposed change and state that no file was written.

## Layout edits

Use `kind: "layout"` in EPUB 3 `changes.repairs` or `changes.repair_groups` with a source digest. Get the resource digest and exact UTF-8 range from `resource.read`. Use only layout edits on that resource in the batch. An empty `before` inserts bytes.

```json
{
  "operation": "changes.preview",
  "source": "/books/novel.epub",
  "source_sha256": "<source digest>",
  "changes": {
    "repairs": [
      {
        "kind": "layout",
        "path": "OPS/chapter.xhtml",
        "repair_sha256": "<resource digest>",
        "offset": 124,
        "before": "<p>",
        "after": "<p class=\"prose\">"
      }
    ]
  }
}
```

- XHTML permits simple wrappers inside the body with at most a class attribute. Use unprefixed `p`, `div`, `span`, `em`, `strong`, `blockquote`, `section`, `article`, `aside`, `figure`, `figcaption`, `ul`, `ol`, `li` or `h1` through `h6`. Preserve all other tokens and body text. `BODY_CHANGED` blocks text changes. Compare `body_before_sha256` and `body_after_sha256` in the preview. Check visual effects separately.
- CSS permits edits to flat rules, including appending a rule or replacing the full stylesheet within the request budget. A top-level `@media` block may contain flat style rules, for example `@media (prefers-color-scheme: dark) { p { color: inherit } }`. Avoid deeper nesting, nested at-rules, escapes and image sets. The candidate must resolve stylesheet references and pass font checks. Use [assets](changes.md#asset-management) for larger files.
- Require an empty trial issue and review the candidate summary before saving. Only EPUBCheck validates the final file for publication.
