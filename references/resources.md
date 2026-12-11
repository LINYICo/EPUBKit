# Resources and images

## Query semantics

| Kind | Selection and result |
| --- | --- |
| `resources` | Manifest entries, optional resource filter and digest |
| `references` | Static incoming references, optional resource filter; issues indicate incomplete coverage |
| `unused` | Conservative unreferenced raster candidates |
| `bytes` | Resource, byte_offset and byte_limit (1–65,536); base64 and next_byte_offset |

## Editing

Reference scanning covers declared XML/CSS, manifest links, recognized URI/IDREF attributes and supported CSS selectors/imports. No external fetching occurs. Reference queries use the same conservative external-resource policy as structural edits: ordinary static links and HTTP/HTTPS OPF metadata links are permitted, while unsupported external resource loads make coverage incomplete. `local` status establishes path resolution, not fragment validity. Unscanned members, unsupported syntax, external/dynamic references and unresolved paths can prevent complete coverage.

Rename supports uniquely declared raster, font, XHTML, SVG, NCX and CSS with unchanged extension; it rebases outgoing relative URIs and updates supported incoming paths/fragments. Count all incoming references including manifest and self references. Reject casefold/file-directory collisions; safe case-only renames are permitted. Anchor rename counts matching incoming fragments, recognized IDREF tokens and local ID selectors. External CSS can be rewritten only with proven direct/imported ownership and no conflicting old/new IDs in other owners. Uncertain fragments, malformed percent encoding and invalid UTF-8 fail safely.

Prefer `resources` and `references` for user-directed cleanup and `resource.remove` for explicit removal. The `unused` / `resource.remove_unused` pair remains available for its narrower eligibility policy. Generic asset writes support raster, static SVG and UTF-8 CSS; special manifest entries, covers, XHTML and reserved files need dedicated operations. Ordinary unreferenced fonts can be removed explicitly. `remove_unused` is restricted to eligible raster images with only a manifest reference, excluding cover and special semantics. Any coverage issue suppresses candidates.

Image transformation creates a new PNG/JPEG/WebP resource from a supported static raster, up to ten million pixels. Width/height must be paired; JPEG requires quality. Lossy encoding or resize requires `allow_lossy`; metadata removal requires `allow_metadata_loss`. Originals remain until separately removed; review reported losses and migrate references explicitly.

Creation, draft publication and existing-book structural scans preserve ordinary absolute HTTP/HTTPS, mailto and tel hyperlinks in XHTML anchor hrefs. The user determines which links to include. They are not local publication references and the engine never fetches them; external resource loads, ambiguous or active URI schemes, scripts, unscanned resources and data URIs remain subject to strict guards. See [EPUB 3.3 resource locations](https://www.w3.org/TR/epub-33/#sec-resource-locations) and the linked-resource distinction (verified 2026-12-10).
