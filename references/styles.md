# CSS

Use `style_inventory` to locate a declaration. For external and embedded rules, pass the last `rule_path` component as `rule`, the preceding components as `parent_path`, and copy `resource`, `path`, `index` and `expected_sha256`. Supply a complete declaration such as `color: blue !important` to `style.declaration_replace`. Use the current snapshot after each edit to the same stylesheet. For inline declarations use `style.inline_replace` with the owning node path and digest.

Query `rules` with `rule_parent` for raw indices. Embedded rules require a static childless head style element. Check property semantics independently of syntax.

Copy between attaches a selected static stylesheet link or head style element to another document, rebasing local references and reusing assets. It rejects duplicates and uncertain dependencies. The agent reviews scope and precedence.

Check `selector` in each relevant document. Static matches omit dynamic states and rendering. A missing match alone cannot justify deletion.

Ordinary recognized attribute selectors and safe presence-only URI/IDREF selectors can be scanned; value-dependent URI/IDREF selectors and uncertain namespaces can block migration. Declaration replacement checks reference impact. A same-property reference-free scalar replacement can avoid unrelated whole-book reference scanning. For color and background-color, this includes RGB, HSL and color-only var() expressions with reference-free arguments. Reference-sensitive edits, including URLs in function arguments, require complete static reference coverage before publication.
