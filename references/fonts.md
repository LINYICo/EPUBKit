# Fonts

## Query semantics

| Kind | Selection and result |
| --- | --- |
| `fonts` | Declared fonts, optional resource and characters; format, permissions and cmap |
| `font_usage` | Resource, node path, optional characters and media_context; authored family candidates |
| `font_references` | Font references, removal eligibility and coverage issues |

## Editing

All font writes require actual license authorization beyond OS/2 embedding flags. Metadata exposes outline, format, names, licenses, width/weight/style, cmap and read-only axes/instances. Font usage collects authored family candidates on the selected node and ancestors plus local faces, conditions and ranges. Default sample is direct text and child tails. Coverage is a union of local cmap mappings, not actual shaping or fallback. Unknown sources, generic/system families and font shorthands remain partial.

Subset retains publication text/attributes, CSS tokens, ASCII, normalization/case variants, mapped marks/punctuation/separators/format characters and retain_text. Supports conservative static TrueType, non-CID CFF1 and limited TrueType variable fonts with verified tables, axes and instances preserved. Unsupported tables, collections, CID/CFF2 and incomplete reference coverage block writes. No size reduction means no change.

Replace preserves path, format and original best Unicode cmap; metrics/rendering equivalence is not guaranteed. Embed appends an explicit @font-face without applying it. Convert creates a separate TTF/OTF/WOFF/WOFF2 resource of the supported outline type; original remains. With `migrate_references=true`, conversion updates supported local font-face sources and format hints. Subset `synchronize_unicode_range=true` intersects supported single-source face ranges with retained cmap. Both opt-ins require `expected_references` from `font_references[].reference_count` (non-manifest references), not generic reference count.

IDPF obfuscation can be inspected in memory; query hashes cover stored bytes. Deobfuscation must be first in the transaction, bind the complete font set and encryption manifest digest, and strictly validate. Signed books, unknown encryption and unsupported manifests remain blocked. No DRM removal, re-obfuscation, font instancing or font production.

`font.deobfuscate` binds the complete resource-to-digest map and the encryption manifest digest.
