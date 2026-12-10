# Tool reference

The CLI uses strict Pydantic JSON contracts. Discover the current schema with `epubkit tools --schema` before constructing requests. The schema defines field types, defaults and operation tags; this guide defines their operational meaning and safety boundaries.

## Commands

| Command | Purpose |
| --- | --- |
| `doctor --smoke` | Runtime readiness and optional EPUB smoke test |
| `tools --schema` | Operation lists and JSON schemas |
| `inspect BOOK --digest --cover-digest` | Package, metadata, protection and optional SHA-256 |
| `query REQUEST.json` | Read-only EPUB or draft queries |
| `execute REQUEST.json` | Ordered edits, creation, export, preview actions or draft operations |
| `validate BOOK` | Official EPUBCheck report |

EPUB queries and edit requests omit a top-level operation tag. Draft queries require `operation: "draft.query"`; other execute request families use their explicit operation tag. Errors return JSON with `error.code`, `error.message` and optional details/notes; failed commands exit nonzero. Schema errors return up to 20 field-level issues and their total count, with the operation or query index when unique, without echoing invalid input.

| Schema | Request |
| --- | --- |
| `request_schema` / `query_schema` | Existing-book edits / queries |
| `create_schema` / `export_schema` | Publication creation / export |
| `prepare_schema` / `preview_action_schema` / `recover_schema` | Preview preparation / actions / output recovery |
| `draft_request_schema` / `draft_query_schema` | Draft operations / queries |

## Queries

`epubkit tools --schema --operation content.replace_text` returns the exact operation contract and shared edit request fields. Use `--operation` for a single native, publication, transaction or draft operation, or `query.batch`. `epubkit tools` lists categories; `epubkit tools --schema --category content` returns only that family's operation schemas and shared edit request fields. Use `query`, `publication`, `transaction` or `draft` for those contract families. The unfiltered schema remains available.

`query.batch` takes source, optional source_sha256 and repairable, and 1–20 query objects without repeated source fields. It opens and verifies one archive/package, returns source_sha256 and ordered results, reuses up to four parsed XHTML documents of at most 2 MiB each and one larger document for text/node queries and bounds aggregate JSON results to 32 MiB. `query_index` identifies a failed query. Reference queries with the same target in one batch share a scan (including count-only and overlapping pages). Other query kinds may parse their own resources.

EPUB queries require `source`. Default kind is `content`. Paginated queries use `offset` (default 0), `limit` (1–100, default 20) and `next_offset`; read all pages for complete orders or counts. `include_digest=true` requests the source SHA-256 and applicable member digests. Resource paths are decoded ZIP paths, not encoded hrefs. Use `epubkit query REQUEST.json --compact` for single or batch EPUB queries to omit unrelated top-level defaults while retaining explicit empty results, issues, pagination and nested fields. Reference queries also return `total` and `coverage_complete`; set `count_only=true` with zero offset to obtain the count without reference rows or pagination. A count with incomplete coverage is partial and must never authorize an edit; edit operations independently recheck their guards.

| Kind | Selection and result |
| --- | --- |
| `content` | Optional resource and literal text; XHTML inventory or exact text/tail matches |
| `metadata` | Root and direct children, optionally one path; node hashes and bounded markup |
| `package` | OPF root, immediate children, metadata/manifest/spine entries; paths, hashes and bounded markup |
| `spine` | Complete manifest ID order, resource, linear flag and properties |
| `navigation` | NAV/NCX entries; `navigation_section`: toc, landmarks, page-list, all |
| `resources` | Manifest entries, optional resource filter and digest |
| `references` | Static incoming references, optional resource filter; issues indicate incomplete coverage |
| `unused` | Conservative unreferenced raster candidates |
| `nodes` | Resource, optional path or XPath; `node_scope` body/head |
| `bytes` | Resource, byte_offset and byte_limit (1–65,536); base64 and next_byte_offset |
| `styles` | External top-level declarations, optional resource and exact selector |
| `rules` | Resource, optional head style path and `rule_parent`; raw CSS tokens and snapshot |
| `selector` | Static CSS selector and optional XHTML resource |
| `style_inventory` | External, embedded and inline declarations with conditions and locations |
| `style_cascade` | Resource, body path, style_property and optional media_context |
| `style_dependencies` | External resource or embedded style path; optional exact selector |
| `fonts` | Declared fonts, optional resource and characters; format, permissions and cmap |
| `font_usage` | Resource, node path, optional characters and media_context; authored family candidates |
| `font_references` | Font references, removal eligibility and coverage issues |

Text search is case-sensitive, non-overlapping and confined to eligible body text/tail slots. Comments, scripts, styles and foreign subtrees are excluded. XPath 1.0 selects element nodes only, with `h` for XHTML; path and XPath are mutually exclusive. XPath is limited to 512 characters and 100,000 document elements; EXSLT regex extensions are disabled. Selector matching is static, not rendering or dynamic state evaluation.

### Digest and position conventions

| Precondition | Value |
| --- | --- |
| `source_sha256` | Entire original file |
| Member `expected_sha256` | Raw uncompressed archive member bytes |
| Node `expected_sha256` | SHA-256 of Unicode subtree serialization without tail |
| `slot_sha256` | Complete current text or tail slot |
| External rule/declaration `expected_sha256` | Serialized rules snapshot returned by `rules` |
| Embedded rule / inline `expected_sha256` | Current XHTML style node / owning node hash |
| `font.embed` `stylesheet_sha256` | Raw stylesheet member digest, not rules snapshot |
| `expected_references` | Count from the complete matching reference query |
| `expected_revision` | Current committed draft revision |

Element paths are one-based element-child positions with root implicit. Node insertion positions and CSS token-list indices are zero-based and include comments; CSS indices also include whitespace. Text offsets are Python Unicode code points. Re-query or bind the actual staged precondition after preceding edits. For consecutive `content.replace_text` operations (including draft edits), `slot_sha256` may be an object such as `{"operation_index": 0}` referencing the zero-based index of an earlier successful text edit in the same uninterrupted text-edit sequence. The referenced operation must have the exact same resource, element path and slot. The engine binds its resulting digest and still checks the explicit current offset and expected text. Other operation types invalidate these bindings. Literal digests retain their original behavior.

## Existing-book edits

An edit request contains `source`, `output`, `source_sha256` and up to 1,000 ordered `operations`. Each operation has its own guard. Business errors inside ordered edits include zero-based operation_index, operation tag, target and submitted preconditions; guard errors provide actual values where available. For dependent operations, prepare a prefix with `staged_queries` (up to 20 query options, without source fields) and use the returned `staged_results` to bind the next edits. These queries see the staged native state before automatic modification timestamps; they do not return a source archive digest. A package query with an empty path selects only the OPF root. Prepare the complete revised plan against the original digest and abort the old preview. Staged queries require an EPUB 3 edit preview; creation and migration are excluded. A fresh preview is required before committing the revised plan. The engine stages changes, reuses parsed objects, flushes dirty resources before dependent operations, and writes one final candidate. Unmodified members retain their content bytes. No-op EPUB 3 edits return without publishing or validating.

### Metadata and cover

| Operation | Key fields |
| --- | --- |
| `metadata.replace` | field, expected, value |
| `metadata.add` | field, expected_count, value |
| `metadata.remove` | field, expected |
| `metadata.node_add` | path, expected_sha256, position, markup |
| `metadata.node_replace` / `metadata.node_remove` | path, expected_sha256, markup for replacement |
| `metadata.identifier_replace` | id, expected, value |
| `cover.replace` | resource, expected_sha256, image, image_sha256 |
| `cover.set` | expected_resource, resource, expected_sha256 for selected image |

Plain metadata edits reject duplicates/ambiguity and blank required title or language. Identified nodes, the last required values and managed modification timestamps are protected. EPUB 3 metadata node edits support selected DC, property metadata and metadata link elements with valid refinement targets; replacement preserves node type and ID. Identifier replacement preserves the ID and updates the associated NCX UID where supported. Migrate EPUB 2 before these EPUB 3-specific operations.

Cover replacement retains the declared format, path and ID by default (including static SVG). To replace with a new resource, provide destination, id and media_type together; the new declared cover must match its extension and validated bytes. Existing image resources remain. Cover declaration changes do not delete images or edit cover-page links automatically.

### Content

| Operation | Key fields |
| --- | --- |
| `content.replace_text` | target, slot_sha256, offset, expected, value |
| `content.replace_range` | resource, container_path, expected_sha256, start/end, start_offset/end_offset, expected, value |
| `content.node_add` | resource, path to parent, expected_sha256, position, markup |
| `content.node_replace` / `content.node_remove` | resource, path, expected_sha256, markup for replacement |
| `content.node_move` / `content.node_copy` | resource, path, expected_sha256, parent_path, parent_sha256, position |
| `content.node_move_between` / `content.node_copy_between` | Same node/parent guards plus destination |
| `content.attribute` | resource, path, expected_sha256, name, expected, value |
| `content.anchor_rename` | resource, expected_sha256, expected_id, value, expected_references |

A TextLocation contains resource, path and slot (text/tail). Text ranges use inclusive start and exclusive end offsets within a supported inline container. Replacement uses the initial slot's formatting and preserves markup. `across_blocks=true` permits compatible adjacent sibling text blocks, using their common parent hash and literal newline separators in expected text; no implicit paragraph joining or deletion. Set nested_blocks=true together with across_blocks=true to select ordered text leaves under a supported common ancestor without flattening intermediate elements.

Node operations reject unsafe fragments, scripts, event handlers and duplicate IDs. Removal/move preserves outside tail text. Copying IDs requires explicit replacement markup. `scope=head` supports selected static title/meta/style/link nodes and insertion, not arbitrary head scripts or root removal. Attribute edits support selected static attributes, including guarded href/src, inline style, EPUB semantics, selected ARIA attributes and table/image attributes; null expected/value represents absence/removal.

Cross-document movement requires distinct non-navigation documents, compatible context and complete supported references. It relocates incoming fragments and outgoing URIs, retains IDREFs only when endpoints remain together, and recalculates supported NCX ordering. Ambiguous CSS fragment scope and anchor collisions block the edit. Cross-document copy uses the same guards and outgoing reference relocation, preserves source and incoming links, and rejects destination ID collisions.

### Chapters and navigation

| Operation | Key fields |
| --- | --- |
| `package.attribute` | path (empty for OPF root), expected_sha256, name, expected, value |
| `spine.item_add` / `spine.item_remove` | idref, expected_sha256, position for add; optional linear/properties for add |
| `spine.reorder` | expected, order |
| `navigation.rename` | section, resource, path, expected_href, expected, value |
| `navigation.node_add` / `navigation.node_remove` / `navigation.node_move` / `navigation.target_replace` | section, resource, expected_sha256 (section digest), path, parent_path, position, label, href as applicable |
| `chapter.add` | resource, id, title, language, source, sha256, format, expected_order, position |
| `chapter.remove` | resource, expected_sha256, expected_order, expected_label |
| `chapter.split` | resource, expected_sha256, expected_order, boundary, destination, id, title |
| `chapter.merge` | resource, expected_sha256, following, following_sha256, expected_order |

Spine reorder requires an exact ID permutation; it does not rewrite navigation. Rename edits plain labels only. NCX queries support toc only; migrate for other NAV sections.

Package attributes include root prefix/dir/xml:lang, manifest properties/fallback/media-overlay, spine page-progression-direction, itemref linear/properties. Missing/cyclic fallbacks, protected manifest properties and loss of all linear entries are rejected. Spine add binds the spine hash; removal binds the itemref hash and rejects identified entries. These operations do not automatically synchronize navigation.

Independent navigation operations require EPUB 3 with NAV only and an existing section. Query navigation for section_sha256 and label paths. Add uses a label, local spine href, optional parent label path and zero-based list position; move uses path, optional parent path and position after detachment; remove uses path; target replacement uses path and href. Verify fragment targets. Nested edits are TOC-only; NCX synchronization is not automatic for these operations.

Default chapter operations require a unique linear EPUB 3 Spine and simple flat NAV. Add/remove reject conflicting package semantics and unsupported incoming references; the last chapter cannot be removed. Split boundary counts retained top-level body elements; merge combines adjacent chapters with compatible heads/bodies. Default split/merge require same-directory paths and reject additional incoming links.

For add/remove, navigation_sha256 opts into supported nested NAV with one primary whole-document link per spine item. Removal rejects other incoming links or nested chapters; insertion selects an explicit spine position. NCX is excluded from this add/remove mode.

`migrate_references=true` on split/merge permits supported linked chapters, cross-directory relocation, nested NAV and synchronized NCX. Both TOCs must have one primary whole-document link per Spine entry in order. Split routes links by anchor partition and moves an unambiguous trailing subtree. Merge requires an existing ID on the following chapter's first block and preserves TOC labels as fragment links. Supported NCX pageTarget/navTarget, depth and playOrder are synchronized. Unknown fragments/CFIs, cross-boundary IDREFs, inconsistent NCX, duplicate IDs, incompatible markup and uncertain CSS scope remain blockers.

### Resources

| Operation | Key fields |
| --- | --- |
| `resource.rename` | resource, expected_sha256, destination, expected_references |
| `resource.add` | resource, id, media_type, source, sha256 |
| `resource.replace` | resource, expected_sha256, source, sha256 |
| `resource.remove` / `resource.remove_unused` | resource, expected_sha256 |
| `image.transform` | resource, expected_sha256, destination, id, format; optional dimensions/quality and loss flags |

Reference scanning covers declared XML/CSS, manifest links, recognized URI/IDREF attributes and supported CSS selectors/imports. No external fetching occurs. `local` status establishes path resolution, not fragment validity. Unscanned members, unsupported syntax, external/dynamic references and unresolved paths can prevent complete coverage.

Rename supports uniquely declared raster, font, XHTML, SVG, NCX and CSS with unchanged extension; it rebases outgoing relative URIs and updates supported incoming paths/fragments. Count all incoming references including manifest and self references. Reject casefold/file-directory collisions; safe case-only renames are permitted. Anchor rename counts matching incoming fragments, recognized IDREF tokens and local ID selectors. External CSS can be rewritten only with proven direct/imported ownership and no conflicting old/new IDs in other owners. Uncertain fragments, malformed percent encoding and invalid UTF-8 fail safely.

Generic asset writes support raster, static SVG and UTF-8 CSS; special manifest entries, covers, XHTML and reserved files need dedicated operations. Ordinary unreferenced fonts can be removed explicitly. `remove_unused` is restricted to eligible raster images with only a manifest reference, excluding cover and special semantics. Any coverage issue suppresses candidates.

Image transformation creates a new PNG/JPEG/WebP resource from a supported static raster, up to ten million pixels. Width/height must be paired; JPEG requires quality. Lossy encoding or resize requires `allow_lossy`; metadata removal requires `allow_metadata_loss`. Originals remain until separately removed; review reported losses and migrate references explicitly.

### CSS

| Operation | Key fields |
| --- | --- |
| `style.replace` | resource, rule, selector, declaration, property, expected, expected_important, value, important |
| `style.rule_add` / `style.rule_replace` / `style.rule_remove` | resource, expected_sha256, index, css for add/replace |
| `style.declaration_add` / `style.declaration_replace` / `style.declaration_remove` | resource, expected_sha256, rule, index, css for add/replace |
| `style.inline_add` / `style.inline_replace` / `style.inline_remove` | resource, path, expected_sha256, index, css for add/replace |
| `style.copy_between` | resource, path, expected_sha256, destination, head_sha256, position |

Rule/declaration operations accept `parent_path` for supported nested rule lists and optional XHTML `path` for a static childless head style element. Query `rules` with `rule_parent` for raw indices. Inline operations edit one declaration using node hash and raw token index. All edit values are explicit; CSS syntax checking does not validate complete property grammar.

Copy between attaches a selected static stylesheet link or head style element to another document, rebasing local references and reusing assets. It rejects duplicates and uncertain dependencies. The agent reviews scope and precedence.

Static dependency analysis reports matched/unmatched/partial/unlinked, owner documents, conditions, rule locations and bounded examples. Unmatched does not imply safe deletion.

Authored cascade supports color, font-family, font-size, font-style, font-weight, font-width/font-stretch, line-height, text-align, text-indent, letter-spacing, word-spacing, background-color and display. It ranks supported authored candidates and bounded inheritance. Media context accepts screen or print; complex conditions, layers and dynamic selectors remain partial/precedence_unknown. Relevant font/background/all shorthands remain raw. Variables are reported as dependencies without substitution; unresolved values leave resolved_value unset. No computed CSS, default typography, unit calculation or reader simulation.

Ordinary recognized attribute selectors and safe presence-only URI/IDREF selectors can be scanned; value-dependent URI/IDREF selectors and uncertain namespaces can block migration. A same-property reference-free scalar replacement can avoid unrelated whole-book reference scanning. Color/background-color var() is accepted without resolving variables; actual URLs remain scanned.

### Fonts

| Operation | Key fields |
| --- | --- |
| `font.subset` | resource, expected_sha256, retain_text, license_confirmed |
| `font.convert` | resource, expected_sha256, destination, id, format, license_confirmed |
| `font.replace` | resource, expected_sha256, font, font_sha256, license_confirmed |
| `font.embed` | resource, id, font, font_sha256, format, stylesheet, stylesheet_sha256, family, weight, style, license_confirmed |
| `font.deobfuscate` | encryption_sha256, fonts (complete resource-to-digest map), license_confirmed |

All font writes require actual license authorization beyond OS/2 embedding flags. Metadata exposes outline, format, names, licenses, width/weight/style, cmap and read-only axes/instances. Font usage collects authored family candidates on the selected node and ancestors plus local faces, conditions and ranges. Default sample is direct text and child tails. Coverage is a union of local cmap mappings, not actual shaping or fallback. Unknown sources, generic/system families and font shorthands remain partial.

Subset retains publication text/attributes, CSS tokens, ASCII, normalization/case variants, mapped marks/punctuation/separators/format characters and retain_text. Supports conservative static TrueType, non-CID CFF1 and limited TrueType variable fonts with verified tables, axes and instances preserved. Unsupported tables, collections, CID/CFF2 and incomplete reference coverage block writes. No size reduction means no change.

Replace preserves path, format and original best Unicode cmap; metrics/rendering equivalence is not guaranteed. Embed appends an explicit @font-face without applying it. Convert creates a separate TTF/OTF/WOFF/WOFF2 resource of the supported outline type; original remains. With `migrate_references=true`, conversion updates supported local font-face sources and format hints. Subset `synchronize_unicode_range=true` intersects supported single-source face ranges with retained cmap. Both opt-ins require `expected_references` from `font_references[].reference_count` (non-manifest references), not generic reference count.

IDPF obfuscation can be inspected in memory; query hashes cover stored bytes. Deobfuscation must be first in the transaction, bind the complete font set and encryption manifest digest, and strictly validate. Signed books, unknown encryption and unsupported manifests remain blocked. No DRM removal, re-obfuscation, font instancing or font production.

## Creation and export

`publication.create` requires output, title, language and ordered chapters. Optional identifier (generated UUID if absent), creators, metadata, images, stylesheets, fonts and cover are explicit.

Chapter fields: title, source, sha256, format, optional filename, nav_depth and viewport. TXT is UTF-8, one paragraph per line plus heading. JSON uses text blocks with tags p, h1–h6, pre or blockquote. Static XHTML retains original bytes unless viewport processing is required; HTML conversion normalizes markup. Default chapter paths are `EPUB/text/chapter-0001.xhtml` etc. NAV follows chapter order; first depth is zero and increases by at most one.

Images, stylesheets and licensed fonts supply source, sha256, filename (fonts also license_confirmed). They use `EPUB/images/`, `EPUB/styles/` and `EPUB/fonts/`. Supported image inputs are single-frame PNG/JPEG/GIF/WebP; CSS is UTF-8. Cover names an imported image exactly and supplies title/alt; it creates a cover page. Explicitly link assets from XHTML/CSS. External and data URIs, including external hyperlinks, are rejected in creation. No implicit CSS, fitting or asset discovery.

`layout="pre-paginated"` requires width/height viewport for every chapter and optional cover; existing viewport must agree. Reflowable rejects viewports. Mixed layout and arbitrary SVG spine authoring are outside scope. Inputs and generated XML are bounded; combined imports are limited to 128 MiB.

`publication.export` requires source, source_sha256, distinct output and format (txt/json/html/xhtml). HTML/XHTML require a selected resource; TXT/JSON default to linear XHTML Spine. XHTML exports exact member bytes; HTML normalizes supported namespace markup, TXT extracts text and JSON includes text/markup. Export is bounded to 128 MiB, rejects protected/legacy input and uncertain markup, never overwrites and reports losses and digests. It does not bundle assets or write/validate an EPUB.

Bundle export (`format=bundle`, `.zip`, no resource filter) copies all native file members of an unprotected EPUB 3 under `publication/`, retaining relative links and embedded assets, and writes `manifest.json` with the package path, spine and resource paths. ZIP metadata and directory entries are not retained. The native content is not sanitized or rendered, and remote assets are not fetched. Size and collision guards apply.

## Publication safety

Existing-book structural scans preserve ordinary absolute HTTP/HTTPS, mailto and tel hyperlinks in XHTML anchor hrefs. They are not local publication references; external resource loads, ambiguous URI schemes, scripts, unscanned resources and data URIs remain subject to strict guards. Creation still rejects external hyperlinks. See [EPUB 3.3 resource locations](https://www.w3.org/TR/epub-33/#sec-resource-locations) and the linked-resource distinction (verified 2026-12-10).

EPUB 3.3 is the sole write target (OPF 3.0). Use the latest stable official EPUBCheck (minimum 5.4.0). Validation reports retain the actual checker version. Newer validators may accept later-standard features; successful validation alone does not prove strict EPUB 3.3 conformance. The engine retains its explicit authoring constraints. EPUB 2 input supports inspection and guarded migration. Empty operations migrate legacy input; source-located edits precede migration. Migrate first for EPUB 3-specific operations. Migration maps supported NCX, guide, cover and metadata refinements, normalizes recognized XHTML DTDs and selected legacy date/subject/language/table constructs. Unsupported metadata, invalid URIs or missing required fields stop publication. Migration strictly validates.

`repair_mimetype=true` (default) repairs safely readable noncanonical mimetype packaging. Use `inspect --repairable` and query `repairable=true` to inspect it. Wrong/missing MIME bytes, inconsistent headers, unsafe ZIP paths and prefixed archives are rejected. Repair strictly validates.

Output must be new unless `overwrite_source=true` is explicitly authorized for the exact source digest. Symlink destinations are rejected; advisory locking, identity checks, input and candidate rechecks precede atomic publication. Same-user hostile races and crash durability are not guaranteed. Directory fsync failure reports `validation.durability_issue` after successful publication.

`allow_existing_errors=true` requires explicit approval, eligible EPUB 3 input and unchanged known error resources. Candidate errors must match the same EPUBCheck version and exact diagnostics with multiplicity; fatal, unknown, truncated, changed or new errors fail. Migration/repair cannot use this exception. A published exception has `validated=false` and `validation.baseline_errors_preserved=true`.

| Preview action | Fields |
| --- | --- |
| `transaction.prepare` | plan (edit or create) |
| `transaction.commit` / `transaction.abort` / `transaction.prune` | output, token, manifest_sha256 |
| `transaction.recover` | output, candidate_sha256 |

Prepare returns candidate, candidate_sha256, plan_sha256, token, manifest_sha256 and expires_at (Unix seconds); no publication or EPUBCheck yet. Approval expires after one hour. Commit verifies input and candidate bytes, validates and atomically publishes the approved candidate. Abort removes a verified preview. A verified commit attempt consumes the preview; incorrect manifest hash does not. Prune requires expiry. No background sweeper.

After interruption, check whether output already exists and matches the approved hash; recover verifies/revalidates known output without writing. Successful publication reports published, validated and output_sha256 separately. cleanup_issue or durability_issue does not mean publication failed; inspect the known output before retrying.

Regular input files only; bounded reads reject changed or oversized files. Request/XML limit is 32 MiB, archive limits are 100,000 entries and 4 GiB expanded size, staged bytes 128 MiB, static full-book scan 128 MiB of XML/CSS and 100,000 URI references. Operation-specific limits also apply.

## Drafts

See [SQLite workspace](../docs/SQLite.md) for storage, revision, recovery and structural constraints. Draft requests use explicit operation tags.

| Operation | Key fields |
| --- | --- |
| `draft.create` | output, metadata, layout, optional identifier |
| `draft.query` | source, kind, optional resource/native/characters and pagination |
| `draft.edit` | source, expected_revision, operations |
| `draft.publish` | source, expected_revision, output, optional prepare |
| `draft.backup` / `draft.restore` | source, expected_revision, new output |
| `draft.recover` | source, expected_revision |

Draft edit operations include `draft.chapter_put` (id/chapter), `draft.chapter_remove` (id), `draft.reorder` (order), `draft.metadata_set` (metadata), `draft.asset_put` (asset), `draft.asset_remove` (resource/expected_sha256) and `draft.cover_set` (cover or null). Native text/range/node/attribute and CSS rule/declaration/inline edits reuse current resource guards; supported structural operations include split/merge and cross-document movement. Check the schema for the exact draft subset. Use stable IDs in expected_order. A native query binds the same source and a single resource.

Draft metadata extra uses additional Dublin Core values; licensed font assets retain native bytes. Clear cover selection before removing its image. Unresolved references may persist during ordinary editing; structural edits and publication check the whole reference graph. Integrity is storage validation, not EPUB conformance.

Draft history uses `draft.query` with kind=history. For undo, retain an earlier `draft.backup` checkpoint and submit `draft.undo` with source, expected_revision, checkpoint, checkpoint_revision and checkpoint_sha256. Restoring creates a new revision, preserving prior summaries. See the [SQLite guide](../docs/SQLite.md).

## Standards and APIs

Previously verified 2026-12-09/10. Draft/CR documents describe reference semantics only; the engine targets the supported EPUB 3.3 subset.

- [EPUB 3.3](https://www.w3.org/TR/epub-33/), [Reading Systems 3.3](https://www.w3.org/TR/epub-rs-33/), [EPUBCheck latest](https://github.com/w3c/epubcheck/releases/latest).
- [CSS Cascade 5 (CR)](https://www.w3.org/TR/css-cascade-5/), [Media Queries 4 (CR draft)](https://www.w3.org/TR/mediaqueries-4/), [CSS Fonts 4 (draft)](https://www.w3.org/TR/css-fonts-4/), [CSS Values 3 fragment URLs (CR)](https://www.w3.org/TR/css-values-3/#local-urls), [CSS Values 4 fragment URLs (draft)](https://www.w3.org/TR/css-values-4/#local-urls), [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html).
- [tinycss2](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html), [cssselect2](https://doc.courtbouillon.org/cssselect2/stable/), [FontTools subset](https://fonttools.readthedocs.io/en/stable/subset/), [SQLite references](../docs/SQLite.md#references).

### API review (2026-12-10)

- [tinycss2 block parsing](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html): use `parse_blocks_contents` for nested rule and declaration lists. Reject context-inappropriate nodes; retain raw token positions, syntax checks and conservative reference analysis. Do not expand the supported CSS nesting subset.
- [Python 3.15 zipfile](https://docs.python.org/3.15/library/zipfile.html): member lookup and enumeration use documented `getinfo`, `infolist` and `namelist`. Keep explicit raw ZIP-header and original-name checks, which require CPython stream/name metadata, to preserve mimetype and ambiguous-member defenses.
- [Python sqlite3](https://docs.python.org/3.15/library/sqlite3.html): retain explicit autocommit mode, transactions, backup and rollback semantics. Do not change the database schema or journal policy.
- Pydantic v2 model validation/schema APIs, Typer commands, lxml parser/XPath, cssselect2 static selectors, FontTools TTFont/subset, Brotli support via FontTools and Pillow Image/Resampling remain the supported API families. Existing pytest/Hypothesis and Memray commands remain appropriate. See [reviewed versions](environment.md#reviewed-toolchain).
