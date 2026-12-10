# Package, chapters and navigation

## Query semantics

| Kind | Selection and result |
| --- | --- |
| `package` | OPF root, immediate children, metadata/manifest/spine entries; paths, hashes and bounded markup |
| `spine` | Complete manifest ID order, resource, linear flag and properties |
| `navigation` | NAV/NCX entries; `navigation_section`: toc, landmarks, page-list, all |

## Editing

Spine reorder requires an exact ID permutation; it does not rewrite navigation. Rename edits plain labels only. NCX queries support toc only; migrate for other NAV sections.

Package attributes include root prefix/dir/xml:lang, manifest properties/fallback/media-overlay, spine page-progression-direction, itemref linear/properties. Missing/cyclic fallbacks, protected manifest properties and loss of all linear entries are rejected. Spine add binds the spine hash; removal binds the itemref hash and rejects identified entries. These operations do not automatically synchronize navigation.

Independent navigation operations require EPUB 3 with NAV only and an existing section. Query navigation for section_sha256 and label paths. Add uses a label, local spine href, optional parent label path and zero-based list position; move uses path, optional parent path and position after detachment; remove uses path; target replacement uses path and href. Verify fragment targets. Nested edits are TOC-only; NCX synchronization is not automatic for these operations.

Default chapter operations require a unique linear EPUB 3 Spine and simple flat NAV. Add/remove reject conflicting package semantics and unsupported incoming references; the last chapter cannot be removed. Split boundary counts retained top-level body elements; merge combines adjacent chapters with compatible heads/bodies. Default split/merge require same-directory paths and reject additional incoming links.

For add/remove, navigation_sha256 opts into supported nested NAV with one primary whole-document link per spine item. Removal rejects other incoming links or nested chapters; insertion selects an explicit spine position. NCX is excluded from this add/remove mode.

`migrate_references=true` on split/merge permits supported linked chapters, cross-directory relocation, nested NAV and synchronized NCX. Both TOCs must have one primary whole-document link per Spine entry in order. Split routes links by anchor partition and moves an unambiguous trailing subtree. Merge requires an existing ID on the following chapter's first block and preserves TOC labels as fragment links. Supported NCX pageTarget/navTarget, depth and playOrder are synchronized. Unknown fragments/CFIs, cross-boundary IDREFs, inconsistent NCX, duplicate IDs, incompatible markup and uncertain CSS scope remain blockers.
