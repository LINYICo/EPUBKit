# Standards and APIs

Previously verified 2026-12-09/10. Draft/CR documents describe reference semantics only; the engine targets the supported EPUB 3.3 subset.

- [EPUB 3.3](https://www.w3.org/TR/epub-33/), [Reading Systems 3.3](https://www.w3.org/TR/epub-rs-33/), [EPUBCheck latest](https://github.com/w3c/epubcheck/releases/latest).
- [CSS Cascade 5 (CR)](https://www.w3.org/TR/css-cascade-5/), [Media Queries 4 (CR draft)](https://www.w3.org/TR/mediaqueries-4/), [CSS Fonts 4 (draft)](https://www.w3.org/TR/css-fonts-4/), [CSS Values 3 fragment URLs (CR)](https://www.w3.org/TR/css-values-3/#local-urls), [CSS Values 4 fragment URLs (draft)](https://www.w3.org/TR/css-values-4/#local-urls), [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html).
- [tinycss2](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html), [cssselect2](https://doc.courtbouillon.org/cssselect2/stable/), [FontTools subset](https://fonttools.readthedocs.io/en/stable/subset/), [SQLite references](../docs/SQLite.md#references).

## API review (2026-12-10)

- [tinycss2 block parsing](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html): use `parse_blocks_contents` for nested rule and declaration lists. Reject context-inappropriate nodes; retain raw token positions, syntax checks and conservative reference analysis. Do not expand the supported CSS nesting subset.
- [Python 3.15 zipfile](https://docs.python.org/3.15/library/zipfile.html): member lookup and enumeration use documented `getinfo`, `infolist` and `namelist`. Keep explicit raw ZIP-header and original-name checks, which require CPython stream/name metadata, to preserve mimetype and ambiguous-member defenses.
- [Python sqlite3](https://docs.python.org/3.15/library/sqlite3.html): retain explicit autocommit mode, transactions, backup and rollback semantics. Do not change the database schema or journal policy.
- Pydantic v2 model validation/schema APIs, Typer commands, lxml parser/XPath, cssselect2 static selectors, FontTools TTFont/subset, Brotli support via FontTools and Pillow Image/Resampling remain the supported API families. Existing pytest/Hypothesis and Memray commands remain appropriate. See [reviewed versions](environment.md#reviewed-toolchain).
- Legacy XHTML DTD identifiers: [XHTML 1.0 DTDs](https://www.w3.org/TR/xhtml1/dtds.html) and [XHTML 1.1 conformance](https://www.w3.org/TR/xhtml11/conformance.html), reviewed 2026-12-10. The exact HTTPS transport aliases of the already accepted W3C system identifiers are recognized without fetching any DTD; the public identifier, document type, entity rejection and strict EPUB 3.3 output policy remain unchanged.

## Toolchain update review (2026-12-11)

- [uv 0.13.14](https://github.com/astral-sh/uv/releases/tag/0.13.14) and [build backend](https://docs.astral.sh/uv/concepts/build-backend/): resolver, archive extraction and error-handling fixes do not require configuration changes. Keep the reviewed backend pin and project-local managed Python; the verified download fallback is still needed.
- [Ruff 0.17.7](https://github.com/astral-sh/ruff/releases/tag/0.17.7): parser fixes and lint-rule name changes require no change to the existing default lint and format commands.
- [ty 1.4.0](https://github.com/astral-sh/ty/releases/tag/1.4.0): uv integration requires at least uv 0.13.2, already satisfied. The renamed unused-coroutine diagnostic has no explicit project configuration; retain strict Pydantic contracts rather than adopting new lax coercions.
- [Hypothesis 6.170.37–44 and 6.171.0](https://hypothesis.readthedocs.io/en/latest/changelog.html): the patch releases improve shrinking, parametrized settings, deterministic generation, database events and NumPy typing. Version 6.171.0 incorporates HypoFuzz as an optional coverage-guided fuzzing tool. Retain the existing core strategies and test decorators; the optional fuzz extra is not required for regression testing.

The dependency update at `7fe70c2` passed [macOS checks](https://github.com/LINYICo/EPUBKit/actions/runs/48729620580), [Linux verification](https://github.com/LINYICo/EPUBKit/actions/runs/48729620658) and [real EPUB benchmarks](https://github.com/LINYICo/EPUBKit/actions/runs/48729620507). No production API migration was identified. GitHub's separately generated pip dependency graph failed because the Dependabot Python environment could not satisfy the project's 3.15.3 minimum; retain that minimum.

## Hyperlinks and accessibility (2026-12-11)

- [EPUB 3.3 resource model](https://www.w3.org/TR/epub-33/#sec-resource-locations): external hyperlinked content is distinct from publication resources; preserve ordinary static hyperlinks under a shared creation and edit policy without fetching them.
- [EPUB Accessibility 1.1](https://www.w3.org/TR/epub-a11y-11/), [techniques](https://www.w3.org/TR/epub-a11y-tech-11/) and [WCAG](https://www.w3.org/WAI/standards-guidelines/wcag/): expose and edit authored facts and discovery metadata using existing contracts. An accessibility conformance claim requires evaluation; EPUBCheck acceptance is not such an evaluation. See [Accessibility](accessibility.md).

## Runtime API and query review (2026-12-11)

- [Python 3.15 itertools](https://docs.python.org/3.15/library/itertools.html): use `pairwise` for adjacent validation error locations, avoiding a sliced sequence. Use `islice` with [lxml element iteration](https://lxml.de/apidoc/lxml.etree.html) for element-only positional lookup; retain full XPath for caller-authored expressions and preserve one-based element paths.
- [tinycss2 1.5.1 API](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html), [Pillow 13 deprecations](https://pillow.readthedocs.io/en/stable/deprecations.html) and [FontTools TTFont](https://fonttools.readthedocs.io/en/stable/ttLib/ttFont.html): inspected parser, image transformation and font inspection calls. The existing block parser, Resampling enum, TTFont context and cmap APIs remain supported; no speculative migration to development releases.
- Query validation uses the same required-field table as schema generation. Batch requests validate before executing queries, construct each request once and group same-target reference scans. All reference scans use one conservative policy; ordinary external hyperlinks remain permitted. The obsolete per-scan policy flag was removed.
- [Python 3.15 hashlib](https://docs.python.org/3.15/library/hashlib.html#file-hashing): use `file_digest` on staged `BytesIO` streams. Keep bounded streaming reads on ZIP members because the public `ZipFile.open` return type does not guarantee the file-digest protocol; ty rejects that migration. [ZipFile.getinfo](https://docs.python.org/3.15/library/zipfile.html#zipfile.ZipFile.getinfo) provides direct protection-marker lookup without building a full member-name set. Keep archive validation, size limits and raw local-header checks.
- [Pydantic migration and performance](https://docs.pydantic.dev/latest/migration/), [Typer release notes](https://typer.tiangolo.com/release-notes/), [cssselect2 0.10.1 API](https://doc.courtbouillon.org/cssselect2/stable/api_reference.html) and [sqlite3](https://docs.python.org/3.15/library/sqlite3.html): retain current strict v2 validation/serialization, command decorators, selector compilation and explicit keyword-only SQLite connection options. Do not replace explicit BEGIN IMMEDIATE/COMMIT/ROLLBACK with implicit transaction control.

## Migration and acceptance review (2026-12-11)

- [EPUB 3.3 last modified date](https://www.w3.org/TR/epub-33/#sec-metadata-last-modified): historical EPUB 2 modification dates describe the source publication via a refined [schema:dateModified](https://schema.org/dateModified) property. The validator requires full UTC timestamps even for refined dcterms:modified; the Schema.org property permits dates without an invented time. The new package keeps exactly one current unrefined UTC modification timestamp. No invented time of day is added to historical dates.
- [DCMI Date Modified](https://www.dublincore.org/specifications/dublin-core/dcmi-terms/terms/modified/): preserve the supplied date and its subject. EPUB 3.3 output conformance is independently tested using the official 5.3.0 validator, in addition to the current stable production validator.
- [EPUB 3.3 manifest SVG property](https://www.w3.org/TR/epub-33/#sec-svg): declare inline SVG based on the actual document namespace. If a legal legacy XHTML title is empty, only copy a unique document-level NCX label; ambiguous or missing authored labels require review.

## JSON and URI input review (2026-12-12)

- [RFC 8259](https://www.rfc-editor.org/rfc/rfc8259.html), sections 4, 6, 8 and 9: reject duplicate object fields, nonfinite numbers, unpaired surrogate strings and excessive nesting at request and validator-report boundaries.
- [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html), section 5.2: validate decoded resource path segments before normalization; a final dot segment denotes a directory rather than a file. Local EPUB resources retain the existing archive-relative safety restrictions.

## Toolchain update review (2026-12-12)

- [Hypothesis 6.173.2](https://pypi.org/project/hypothesis/6.173.2/) resolved in the project environment. The existing property tests use the same strategies and decorators.
- [EPUBCheck v5.4.0](https://github.com/w3c/epubcheck/releases/tag/v5.4.0) matches the local validator and the latest stable release.

## Dispatch review (2026-12-12)

- [Python 3.15 lazy imports](https://docs.python.org/3.15/reference/simple_stmts.html#the-import-statement) defer module-level imports until first use. Exact operation discovery can resolve a CSS request schema without loading Draft storage or native editors.
