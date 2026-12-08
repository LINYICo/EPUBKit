# Implemented commands

- `epubkit doctor --smoke`: report environment and optionally run a real creation/query/validation smoke test.
- `epubkit tools --schema`: list implemented operations and their request schema.
- `epubkit inspect BOOK --digest --cover-digest`: inspect metadata, declared cover and source/cover SHA-256. Omit digest flags for lightweight reads.
- `epubkit query REQUEST.json`: execute a bounded read-only query.
- `epubkit execute REQUEST.json`: apply ordered compatible edits, create a publication, or prepare/commit/abort a transaction.
- `epubkit validate BOOK`: official EPUBCheck report.

## Edit operations

All requests bind the source SHA-256 and require a distinct output.

- metadata.replace: field, expected, value (the operation tag may be omitted for compatibility).
- metadata.add: field, expected_count, value; existing duplicate values are rejected.
- metadata.remove: field, expected; exactly one plain-text match. Identified metadata and the last title or language cannot be removed.
- cover.replace: resource, expected_sha256, image (local file), image_sha256. Requires an existing EPUB 2 or EPUB 3 declared cover and the same raster media type. Existing URI, manifest ID, and all references remain unchanged. No automatic conversion or image recompression.

Supported metadata fields are exposed by tools. Identifier changes, arbitrary OPF extensions, cover insertion/removal, SVG replacement are not supported by these operations. See Preview, commit and abort below for prepared transactions.

An unchanged request returns the source without validation or output. Invalid or ambiguous targets, changed source/image digests, validation failure, and output collisions abort publication.


## XHTML query and precise text edits

`epubkit query REQUEST.json` accepts source, optional resource (decoded ZIP path), optional literal text, offset, limit (1–100) and include_digest. Without text it lists declared XHTML documents in manifest order. With text it searches editable body text and tail slots, case-sensitively, in document order within each XHTML document. Comments and their tails, non-XHTML subtrees, scripts and styles are excluded. Results include a bounded context, element-child path (1-based, root implicit), slot, character offset and SHA-256 of the entire slot. Pagination returns next_offset when more results exist. Set include_digest to true for a subsequent write.

`content.replace_text` takes target, slot_sha256, offset, expected and value. Copy the target and digest from query, supply the observed expected text and desired replacement. Offsets are Python Unicode code point offsets. Multiple edits to the same slot must use the digest and offset of the current slot after preceding edits; a stale slot aborts the whole transaction. Empty value deletes the matched substring. Markup, attributes, scripts, styles and excluded subtrees are not replaced. Cross-node text matches are not yet supported. Unresolved entities and unsupported DTDs fail safely. Modified XHTML is serialized once, and unmodified archive entries retain their content bytes.

## Reading order, navigation and resource inventory

The content (default), spine, navigation and resources query kinds are described here; additional kinds are described below. All use the same pagination and optional source digest. Spine entries expose manifest ID, resolved resource, linear and properties. Resource inventory lists manifest IDs, media types, properties, local paths or resolution issues; it is not a complete reference graph. Navigation lists EPUB 3 toc NAV and referenced NCX (EPUB 2 or optional EPUB 3), including hierarchical depth, exact node path, label, raw href and editability. Landmarks and page lists are unchanged.

spine.reorder takes expected and order, complete ordered ID lists; the order must be an exact permutation with no duplicate IDs. It only changes Spine reading order; directory hierarchy and links remain unchanged. The Agent must review consistency with navigation before requesting it. navigation.rename takes resource, path, expected_href, expected, value from a navigation result. Only plain-text labels are changed; links and structure are preserved. NAV and text operations share the same native XML tree. EPUBCheck validates the final candidate. Chapter structure operations and guarded reference updates are described below.

## Static resource references and image paths

Query kind references scans OPF, declared XHTML, SVG, NCX, external and inline CSS. Optional resource filters incoming references by decoded archive path. Entries include source, attribute, raw URI, resolved path, fragment and status; issues indicate incomplete coverage. Pagination is required for a full incoming count. No external resources are fetched. This is a static partial index, not a complete dynamic graph.

resource.rename requires resource, expected_sha256 (original image bytes), destination (decoded archive path), and expected_references (all incoming entries including manifest). It supports uniquely declared passive raster images with the same extension. It updates recognized static local URI references, preserves supported fragment suffixes (local URI queries are rejected), and streams the original image bytes to the new ZIP entry. Unknown or unresolved coverage, unsupported CSS references, scripts, unscanned members, and collisions block the rename. The operation currently requires its own transaction; general chapter relocation and non-raster renames remain unsupported. Explicit asset removal is documented below. No-op requests return the source.

To obtain the image digest, query kind resources with resource set to the decoded archive path and include_digest true. A reference query with the same resource returns all known incoming references (including manifest); read all pages and do not proceed if issues is nonempty. Reference status local refers to the resource path only, not validation of its fragment anchor.

Reference scans retain only the requested page; rename scans retain the incoming count and changed resources. They still inspect all relevant entries to report coverage issues. Manifest queries calculate member digests only for the returned page.

## CSS queries and exact declaration edits

Use query kind styles, with optional stylesheet resource and exact selector text filter, to enumerate declarations in top-level qualified rules. Rule and declaration positions are zero-based token-list indices; comments and whitespace occupy positions. The result includes property, serialized value and important flag. Use style.replace with resource, rule, selector, declaration, property, expected, expected_important, value and important. The exact replacement operation edits existing declarations in UTF-8 external stylesheets; nested or malformed rules are rejected. Changes to values are syntax checked, not validated as a complete CSS property grammar. No typography defaults are applied.

Query kind selector requires selector and accepts an optional XHTML resource. It matches actual XML elements using cssselect2, with XHTML default namespace and h/svg prefixes. It is a static DOM query, not cascade or rendering analysis; dynamic states are not evaluated. Pseudo-elements are rejected. Both queries paginate. Multiple CSS operations share one parsed stylesheet and serialize only dirty resources on publication.

Replacement values reject blank values, embedded declarations, parse errors and curly blocks. Existing custom properties are editable only within this conservative syntax subset. Unedited CSS rules retain their parsed content; edited rules may have lexical serialization differences.

## Font inspection and guarded subsetting

Query kind fonts, with optional resource and characters, returns single-face font format, names, embedding flags, weight, glyph count, Unicode cmap coverage, missing requested characters, size and digest. Font collections and obfuscated fonts are not decoded. The cmap coverage is not a shaping or rendering test.

font.subset accepts resource, expected_sha256, retain_text (additional characters) and license_confirmed: true. It requires its own transaction. It retains ASCII plus publication XML/CSS text and attributes, decoded CSS tokens, normalization and case variants, and extra text, intersected with existing cmap coverage. Incomplete static reference coverage blocks the operation. Only conservative static TrueType-outline fonts with supported tables and installable/editable embedding flags are eligible; external license permission must be separately confirmed. All layout features and names are retained where FontTools supports them, and output format and retained cmap are rechecked. A non-smaller result is a no-op. No claim is made about complete CSS-generated text, shaping, future edits or reader rendering. Review fonts and actual reader appearance before distributing. Variable, color, collection, CFF, obfuscated and unusual-table subsetting, embedding and replacement are deferred.

Font character collection shares the static reference scan and does not parse the publication twice. The scan limits analyzed textual resources to 128 MiB for font subsetting. Existing font names and layout features are preserved conservatively; font permissions are checked before scanning the book.

Subsetting also retains existing mapped combining marks, punctuation, separator and format characters, reducing the risk of missing generated punctuation and normalization variants; it does not prove complete rendering coverage.

## Font replacement and embedding

font.replace takes resource, expected_sha256, font (local file), font_sha256 and license_confirmed: true. It preserves the declared path and format, refuses loss of the original best Unicode cmap, and does not guarantee equivalent metrics, layout or rendering. Variable replacement and variation-sequence analysis are deferred.

font.embed takes resource (new decoded archive path), id (new manifest ID), font, font_sha256, format (ttf/otf/woff/woff2), stylesheet (declared existing CSS), stylesheet_sha256, family, weight, style and license_confirmed: true. It adds a font resource and manifest entry in EPUB 3, appends an explicit @font-face declaration without changing existing CSS declarations, and optionally converts the font wrapper using FontTools. It does not apply the new font to any element. Changing TrueType/CFF outline type, signed font conversion, variable conversion and general format migration of existing references are not supported. Both operations require standalone transactions and actual license approval; verify rendered appearance independently.

Embedding checks that the appended font-face is parsed as a separate top-level rule and preserves the existing stylesheet bytes. No existing font-family use is rewritten; a new alias should be chosen deliberately to avoid conflicts with existing declarations.

## Create a new publication

Execute accepts a separate publication.create request (discover create_schema via tools --schema). Supply operation, output, title, language, optional identifier and creators, and ordered chapters with title, source, sha256, format (txt, xhtml or html) and optional filename. EPUB 3 only. Chapter paths are EPUB/text/chapter-0001.xhtml etc. unless filenames are supplied. Generated NAV is flat and follows the requested chapter order. A UUID is generated if identifier is omitted.

TXT is UTF-8, one paragraph per line (including blank lines) plus the explicit chapter heading. XHTML must be valid static XHTML and is copied byte-for-byte. HTML is parsed as UTF-8 with lxml, converted to XHTML and serialized, with title and language filled when missing. Only a conservative subset of static elements and attributes is supported. HTML parsing normalizes markup and is not lossless.

Optional images and stylesheets lists each contain source, sha256 and filename. Single-frame PNG/JPEG/GIF/WebP images are checked and copied to EPUB/images/ without recompression. UTF-8 CSS files are copied to EPUB/styles/ after syntax and reference checks. Chapters must explicitly link them with ../images/FILENAME or ../styles/FILENAME; no stylesheet is applied automatically. Optional cover (filename, title, alt) names an imported image exactly, declares cover-image and creates a cover page at the beginning of Spine and NAV. No automatic discovery, image scaling or default CSS is applied.

All external and embedded data URIs, including ordinary external hyperlinks, are rejected in this creation mode. Links between supplied chapters must target their assigned filenames. Unresolved references, dynamic content, unsupported CSS constructs, stale input digests and output collisions block publication. Each input and generated XML is limited to 32 MiB; the combined imported asset, chapter source and chapter output size is limited to 128 MiB. EPUBCheck and atomic publication are shared with edits. Font imports, rich HTML, hierarchical NAV creation and fixed-layout creation are deferred.

## Chapter structure edits

chapter.add takes resource (new decoded .xhtml archive path), id, title, language, source, sha256, format, expected_order (complete Spine ID list) and position (zero-based insertion index). chapter.remove takes resource, expected_sha256, expected_order and expected_label. Both require standalone transactions and EPUB 3 with a unique linear Spine and one simple flat NAV matching the Spine. Removal is blocked for the last chapter, special manifest attributes, extra package ID references or incoming links other than the manifest and matching TOC entry. Both scan source and candidate references; unsupported or external references block changes. Assets are retained; no implicit cleanup. New chapter links must already resolve in the candidate. Existing files are unchanged except OPF and NAV. Complex navigation and EPUB 2 structural edits are deferred.

chapter.split takes resource, expected_sha256, expected_order, boundary (number of top-level body elements retained in the first document), destination, id and title. chapter.merge takes resource, expected_sha256, following, following_sha256, expected_order. It merges adjacent chapters into the first, retaining its title and directory entry. Both require the simple EPUB 3 flat NAV/Spine subset and same-directory paths. Additional incoming links (including fragment and self links), complex manifest semantics, incompatible heads/body attributes and duplicate IDs block edits. No general anchor migration is implemented. Split copies the head and changes the new document title; merge requires matching heads except title. Existing resource paths and outgoing relative links remain unchanged. Review rendering and pagination after structural edits.

Query kind unused returns eligible unreferenced raster images only, with optional resource filter and digests for the returned page. It excludes the cover, resources with extra Manifest semantics and known package ID references. It scans once and counts inbound references; an eligible image has exactly one reference, its own Manifest entry. Any coverage issue suppresses candidates. resource.remove_unused requires an explicit resource and expected_sha256, runs the same detection again, removes the Manifest item and ZIP entry, and validates the candidate. It is a standalone transaction; no automatic removal of all unused resources. Fonts, CSS and other resource types are excluded. This does not establish full dynamic or reader-specific usage.

## Preview, commit and abort

All modes use execute REQUEST.json. transaction.prepare wraps an existing edit or create request as plan; it builds the exact candidate and returns changes and preview (token, candidate path, candidate_sha256, plan_sha256, manifest_sha256, expires_at Unix seconds). No output is published and EPUBCheck has not yet run. No-op edits return without a preview. The private sibling preview directory holds the candidate and a bounded JSON manifest; it is not a history database.

transaction.commit and transaction.abort take operation, output, token and manifest_sha256 from the prepared result. Commit verifies the manifest, original input hashes and candidate digest, runs EPUBCheck once and publishes the same candidate atomically without overwriting existing output. The approval window is one hour. Abort removes the verified preview without publishing. A verified commit attempt consumes the preview on success or failure; an incorrect manifest hash does not consume it. Expired previews cannot commit and are removed on attempted commit or abort; an abandoned preview is not automatically swept. A crashed process may leave a private directory for manual recovery. Local same-user modification is not a security boundary; crash durability of directory metadata is not guaranteed. The Agent decides cleanup and content actions within the authorized task; the engine does not choose actions autonomously.

## Explicit generic editing primitives

Query kind nodes requires resource and optionally path (one-based element path). Without path it pages over the editable body and descendants; with path it reads exactly that subtree. Each result includes node digest, child count and bounded markup (null when too large). content.node_add takes resource, path to parent, expected_sha256, one explicit XHTML element markup with XHTML namespace, and position (zero-based child index including comments). content.node_replace and content.node_remove take resource, path, expected_sha256, and markup only for replacement. Body cannot be removed/replaced; removal preserves outside tail text. New fragments reject scripts and event handlers. Candidate references and duplicate IDs are checked. Node hashes are SHA-256 of lxml Unicode subtree serialization excluding tail. Re-query or calculate current digests after preceding operations. Only XHTML body nodes are supported.

Query kind rules requires resource and pages over top-level CSS tokens, including whitespace and comments, with a stylesheet_sha256 snapshot (SHA-256 of tinycss2 serialized rules). style.rule_add/replace/remove take resource, expected_sha256, index and css for add/replace. Only simple top-level qualified rules can be edited. style.declaration_add/remove take resource, expected_sha256, rule, index and css for add. Existing style.replace remains the precise declaration update. Indices include whitespace/comments; use the current snapshot after each operation. Nested and at-rule editing, inline CSS CRUD and computed styles are not provided. The Agent supplies all CSS values.

Query kind bytes requires a declared resource, byte_offset (default 0), byte_limit (1–65536), optional include_digest. It returns base64 bytes and next_byte_offset, with whole-resource digest when requested. It may re-decompress earlier bytes on later pages. resource.add takes resource, id, media_type, source and sha256. resource.replace takes resource, expected_sha256, source and sha256. resource.remove takes resource and expected_sha256. Writes cover raster images, static SVG and UTF-8 CSS only, use separate transactions, and check references and EPUBCheck. Special manifest entries, covers, fonts, XHTML, reserved files and protected books are excluded from generic writes; use specialized operations. No automated cleanup policy is implemented.

Input files must be regular files; special files and over-limit request JSON are refused. Local file reads use measured file size with a hard maximum and detect short or growing reads. Merge counts both chapter targets in one source reference scan and still scans the final candidate separately. Deep CSS reference nesting and unknown validator severities fail conservatively. Static checks do not prove reader rendering, CSS semantics or complete anchor migration; EPUBCheck remains mandatory at publication.

Static full-book scans are bounded to 128 MiB of manifest XML/CSS resources and 100,000 URI references; exceeding either limit prevents claims of complete coverage. Final candidate integrity is checked after validation and input rechecking, using the same open file for the digest and fsync. The normal direct and prepared publication paths retain no-overwrite protection. The process does not guarantee hostile same-user filesystem race resistance or directory crash durability.

Input fingerprints retain the submitted absolute source path, including any symlink, so retargeting it to different bytes before approval is rejected. Repeated identical input fingerprints are verified once per verification pass. A destination created during validation is preserved by the no-overwrite publish step. These checks are not a guarantee against malicious concurrent same-user changes.

Prepared commit results can include cleanup_issue when publication succeeded but temporary preview cleanup failed. This is a validated output, not a failed publication; verify its digest and remove only the known private preview directory after inspection. If publication fails and cleanup also fails, the original error is preserved with a cleanup note. After a crash or interrupted response, check whether the intended output exists and matches the approved candidate hash before retrying; run validate if validation status is uncertain. Do not remove or overwrite an existing destination to retry. The engine provides no automatic crash recovery or directory durability guarantee.

Ordered transactions now maintain a bounded staged archive view over the original ZIP. Subsequent structural, font and asset operations read prior changes, including added, removed and renamed resources. Consecutive XHTML/CSS edits reuse parsed objects; before resource-level operations, dirty objects are flushed into the staged view. Final publication writes one ZIP and runs one candidate EPUBCheck. Each operation still enforces its own target and reference preconditions; the staging byte limit is 128 MiB. Previously documented standalone restrictions are superseded by this staged execution model.
