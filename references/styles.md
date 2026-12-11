# CSS

## Query semantics

| Kind | Selection and result |
| --- | --- |
| `styles` | External top-level declarations, optional resource and exact selector |
| `rules` | Resource, optional head style path and `rule_parent`; raw CSS tokens and snapshot |
| `selector` | Static CSS selector and optional XHTML resource |
| `style_inventory` | External, embedded and inline declarations with conditions and locations |
| `style_cascade` | Resource, body path, style_property and optional media_context |
| `style_dependencies` | External resource or embedded style path; optional exact selector |

## Editing

Prefer exact rule and declaration operations for new plans; use `style_inventory` and `rules` to obtain the authored facts and snapshot digests. The older `styles` / `style.replace` pair remains supported for value-guarded top-level replacements.

Rule/declaration operations accept `parent_path` for supported nested rule lists and optional XHTML `path` for a static childless head style element. Query `rules` with `rule_parent` for raw indices. Inline operations edit one declaration using node hash and raw token index. All edit values are explicit; CSS syntax checking does not validate complete property grammar.

Copy between attaches a selected static stylesheet link or head style element to another document, rebasing local references and reusing assets. It rejects duplicates and uncertain dependencies. The agent reviews scope and precedence.

Static dependency analysis reports matched/unmatched/partial/unlinked, owner documents, conditions, rule locations and bounded examples. Unmatched does not imply safe deletion.

Authored cascade supports color, font-family, font-size, font-style, font-weight, font-width/font-stretch, line-height, text-align, text-indent, letter-spacing, word-spacing, background-color and display. It ranks supported authored candidates and bounded inheritance. Media context accepts screen or print; complex conditions, layers and dynamic selectors remain partial/precedence_unknown. Relevant font/background/all shorthands remain raw. Variables are reported as dependencies without substitution; unresolved values leave resolved_value unset. No computed CSS, default typography, unit calculation or reader simulation.

Ordinary recognized attribute selectors and safe presence-only URI/IDREF selectors can be scanned; value-dependent URI/IDREF selectors and uncertain namespaces can block migration. Both value and declaration replacement use reference-impact checks; a same-property reference-free scalar replacement can avoid unrelated whole-book reference scanning. For color and background-color, this includes RGB, HSL and color-only var() expressions with reference-free arguments. Reference-sensitive edits, including URLs in function arguments, require complete static reference coverage before publication.

Selector matching is static, not rendering or dynamic state evaluation.
