# CSS

## Query semantics

| Kind | Selection and result |
| --- | --- |
| `rules` | Resource, optional head style path and `rule_parent`; raw CSS tokens and snapshot |
| `selector` | Static CSS selector and optional XHTML resource |
| `style_inventory` | External, embedded and inline declarations with conditions and locations |
| `style_dependencies` | External resource or embedded style path; optional exact selector |

## Editing

Use `style_inventory` to locate a declaration. For external and embedded rules, pass the last `rule_path` component as `rule`, the preceding components as `parent_path`, and copy `resource`, `path`, `index` and `expected_sha256`. Supply a complete declaration such as `color: blue !important` to `style.declaration_replace`. Use the current snapshot after each edit to the same stylesheet. For inline declarations use `style.inline_replace` with the owning node path and digest.

Rule/declaration operations accept `parent_path` for supported nested rule lists and optional XHTML `path` for a static childless head style element. Query `rules` with `rule_parent` for raw indices. Inline operations edit one declaration using node hash and raw token index. All edit values are explicit; CSS syntax checking does not validate complete property grammar.

Copy between attaches a selected static stylesheet link or head style element to another document, rebasing local references and reusing assets. It rejects duplicates and uncertain dependencies. The agent reviews scope and precedence.

Static dependency analysis reports matched/unmatched/partial/unlinked, owner documents, conditions, rule locations and bounded examples. Unmatched does not imply safe deletion.

Ordinary recognized attribute selectors and safe presence-only URI/IDREF selectors can be scanned; value-dependent URI/IDREF selectors and uncertain namespaces can block migration. Declaration replacement checks reference impact. A same-property reference-free scalar replacement can avoid unrelated whole-book reference scanning. For color and background-color, this includes RGB, HSL and color-only var() expressions with reference-free arguments. Reference-sensitive edits, including URLs in function arguments, require complete static reference coverage before publication.

Selector matching is static, not rendering or dynamic state evaluation.
