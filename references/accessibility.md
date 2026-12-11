# Accessibility

Follow the [EPUB Accessibility 1.1 Recommendation](https://www.w3.org/TR/epub-a11y-11/) and applicable [WCAG](https://www.w3.org/WAI/standards-guidelines/wcag/) requirements; consult the informative [EPUB Accessibility Techniques 1.1 Group Note](https://www.w3.org/TR/epub-a11y-tech-11/). The agent evaluates the publication against the user's accessibility objective and actual content. EPUBCheck verifies EPUB structure and constraints, not accessibility conformance or assistive-technology behavior.

## Discovery metadata

EPUB Accessibility 1.1 requires access mode, accessibility feature and hazard metadata for discoverability, and recommends sufficient access modes and an accessibility summary. Use the actual publication facts and the [discoverability vocabulary](https://www.w3.org/TR/a11y-discov-vocab/).

| Property | Authored fact |
| --- | --- |
| `schema:accessMode` | Sensory or cognitive access mode |
| `schema:accessModeSufficient` | Sufficient set of access modes |
| `schema:accessibilityFeature` | Available accessibility features |
| `schema:accessibilityHazard` | Known hazards or applicable vocabulary value |
| `schema:accessibilitySummary` | Human-readable additional information and known deficiencies |
| `dcterms:conformsTo` | Explicit conformance claim only after evaluation |
| `a11y:certifiedBy` | Actual party responsible for the evaluation |

For creation use `publication.create.metadata` entries such as `{"field":"schema:accessMode","value":"textual"}`. Draft creation or metadata updates use the metadata `extra` field with the same contract. Repeated entries express multiple values. Existing EPUBs use `query.metadata` and guarded `metadata.node_add`, `metadata.node_replace` or `metadata.node_remove` on OPF metadata nodes. A missing claim must remain missing unless supported by evaluation. For an EPUB Accessibility conformance claim, follow section 3.5 of the W3C specification: use the exact conformance string (for example, `EPUB Accessibility 1.1 - WCAG 2.2 Level AA` only if established by evaluation) and name the actual evaluator. The engine preserves an explicit claim; it does not certify its truth. Associate claims, evaluators, evaluation dates, credentials and reports with IDs and refinements using guarded OPF metadata operations when needed. Review existing claims after substantive edits. Do not invent access modes, features, hazards, alternative descriptions or certification.

## Content inspection and editing

Use `query.spine` and `query.navigation` for order and navigation. Use `query.nodes` with a declared XHTML resource and XPath (the `h` prefix denotes XHTML) to inspect targeted markup, for example:

| Fact | XPath |
| --- | --- |
| Images without an alt attribute | `//h:img[not(@alt)]` |
| Images with explicitly empty alt | `//h:img[@alt='']` |
| Heading elements | `//h:h1\|//h:h2\|//h:h3\|//h:h4\|//h:h5\|//h:h6` |
| Tables and header associations | `//h:table\|//h:th\|//h:td[@headers]` |
| Semantic roles and language changes | `//*[@role or @lang or @xml:lang]` |
| Links and link text | `//h:a[@href]` |

The same native node queries work in drafts. Use the current schema and node digests for explicit attribute and node edits. Read all pages, distinguish missing from empty attributes, and review actual reading order, language, navigation, table semantics, alternative text quality and media alternatives. Use resource bytes or draft text queries when document-level attributes or unsupported markup need inspection. Do not claim that a static selector covers the entire standard. The agent or user performs semantic and reader/assistive-technology evaluation; retain unsupported legal content and report unresolved findings.
