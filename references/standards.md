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
