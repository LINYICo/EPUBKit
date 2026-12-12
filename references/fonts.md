# Fonts

## Query semantics

| Kind | Selection and result |
| --- | --- |
| `fonts` | Declared fonts, optional resource and characters; format, permissions and cmap |

## Editing

All font writes require actual license authorization beyond OS/2 embedding flags. Metadata exposes outline, format, names, licenses, width/weight/style, cmap and read-only axes/instances. Use `references` with the font resource for incoming links and `style_inventory` for authored declarations. Check actual shaping and fallback separately.

Replace preserves path, format and original best Unicode cmap; metrics/rendering equivalence is not guaranteed. Embed appends an explicit @font-face without applying it.

IDPF obfuscation can be inspected in memory; query hashes cover stored bytes. `font.deobfuscate` must be first in the transaction, bind the complete resource-to-digest map and encryption manifest digest, and strictly validate. Signed books, unknown encryption and unsupported manifests remain blocked. No DRM removal, re-obfuscation, font instancing or font production.
