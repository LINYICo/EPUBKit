# Content, metadata and cover

## Query semantics

| Kind | Selection and result |
| --- | --- |
| `content` | Optional resource and literal text; XHTML inventory or exact text/tail matches |
| `metadata` | Root and direct children, optionally one path; node hashes and bounded markup |
| `nodes` | Resource, optional path or XPath; `node_scope` body/head |

## Metadata and cover

Plain metadata edits reject duplicates/ambiguity and blank required title or language. Identified nodes, the last required values and managed modification timestamps are protected. EPUB 3 metadata node edits support selected DC, property metadata and metadata link elements with valid refinement targets; replacement preserves node type and ID. Identifier replacement preserves the ID and updates the associated NCX UID where supported. Migrate EPUB 2 before these EPUB 3-specific operations.

Cover replacement retains the declared format, path and ID by default (including static SVG). To replace with a new resource, provide destination, id and media_type together; the new declared cover must match its extension and validated bytes. Existing image resources remain. Cover declaration changes do not delete images or edit cover-page links automatically.

## Content

Text ranges use inclusive start and exclusive end offsets within a supported inline container. Replacement uses the initial slot's formatting and preserves markup. `across_blocks=true` permits compatible adjacent sibling text blocks, using their common parent hash and literal newline separators in expected text; no implicit paragraph joining or deletion. Set nested_blocks=true together with across_blocks=true to select ordered text leaves under a supported common ancestor without flattening intermediate elements.

Node operations reject unsafe fragments, scripts, event handlers and duplicate IDs. Removal/move preserves outside tail text. Copying IDs requires explicit replacement markup. `scope=head` supports selected static title/meta/style/link nodes and insertion, not arbitrary head scripts or root removal. Attribute edits support selected static attributes, including guarded href/src, inline style, EPUB semantics, selected ARIA attributes and table/image attributes; null expected/value represents absence/removal.

Cross-document movement requires distinct non-navigation documents, compatible context and complete supported references. It relocates incoming fragments and outgoing URIs, retains IDREFs only when endpoints remain together, and recalculates supported NCX ordering. Ambiguous CSS fragment scope and anchor collisions block the edit. Cross-document copy uses the same guards and outgoing reference relocation, preserves source and incoming links, and rejects destination ID collisions.

Text search is case-sensitive, non-overlapping and confined to eligible body text/tail slots. Comments, scripts, styles and foreign subtrees are excluded. XPath 1.0 selects element nodes only, with `h` for XHTML; path and XPath are mutually exclusive. XPath is limited to 100,000 document elements; EXSLT regex extensions are disabled. For `content.node_add`, the path and hash identify the parent; for replace/remove, they identify the target.
