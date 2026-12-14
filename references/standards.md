# Standards and APIs

EPUBKit writes EPUB 3.3. Draft specifications inform interpretation only. Introducing newer authoring features requires approval. Use the latest official stable EPUBCheck and the documented approval policy for existing errors.

## Batch queries and Draft writes · 2026-12-14

- For external CSS, [SHA-256](https://docs.python.org/3/library/hashlib.html#hashlib.sha256) covers the serialized UTF-8 rules. A [memoryview](https://docs.python.org/3/library/stdtypes.html#memoryview) excludes the encoding marker from the snapshot while preserving it in the output bytes.
- [Python cached properties](https://docs.python.org/3/library/functools.html#functools.cached_property) keep read-only inventories and navigation readers on a single query session. External CSS queries retain at most one parsed sheet.
- [XML character data](https://www.w3.org/TR/xml/#syntax) and [UTF-8 serialization](https://lxml.de/apidoc/lxml.etree.html#lxml.etree.tostring) bound additional text in an already rewritten slot by five bytes per character (`&amp;`). Measure the first change, slot switches and uncertain sizes exactly. Check the final serialized resource before committing.
- [Pydantic model copies](https://docs.pydantic.dev/latest/concepts/models/#model-copy) isolate mutable page results. Keep member digests local to a batch and omit them from requests that do not select them.
- [SQLite conditional updates](https://www.sqlite.org/lang_update.html) and [cursor row counts](https://docs.python.org/3.15/library/sqlite3.html#sqlite3.Cursor.rowcount) guard native Draft writes against a stale resource digest inside the existing transaction.

## Editing and digests · 2026-12-13

- [lxml serialization](https://lxml.de/apidoc/lxml.etree.html#lxml.etree.tostring) uses UTF-8 bytes with the element tail excluded for node digests. Check the same digest against the UTF-8 encoding of returned markup.
- [Pydantic models](https://docs.pydantic.dev/latest/concepts/models/) share the resource, path and digest fields of related edit requests. Compare the generated operation schemas after changes to common fields.

## Reference scanning and contracts · 2026-12-13

- [Selectors Level 4](https://www.w3.org/TR/selectors-4/#the-nth-child-pseudo) and [reverse counting](https://www.w3.org/TR/selectors-4/#the-nth-last-child-pseudo) define a selector list after `of`. Track ID selectors there during inspection and editing of existing styles.
- [SQLite integer storage](https://www.sqlite.org/datatype3.html#storage_classes_and_datatypes) bounds nonnegative Draft page offsets at `2**63 - 1`.
- [typing.assert_never](https://docs.python.org/3/library/typing.html#typing.assert_never) checks that transaction dispatch handles the full edit union.

## Snapshot storage and archive writes · 2026-12-13

- [SQLite read transactions](https://www.sqlite.org/lang_transaction.html) provide a consistent view while the builder reads metadata and verified resource bytes.
- [SpooledTemporaryFile](https://docs.python.org/3.15/library/tempfile.html#tempfile.SpooledTemporaryFile) rolls over to temporary storage when the compressed snapshot exceeds 4 MiB. [ZipFile.open](https://docs.python.org/3.15/library/zipfile.html#zipfile.ZipFile.open) supports sequential member writes. Close each member before opening the next one.

## Publication and migration

- [EPUB 3.3](https://www.w3.org/TR/epub-33/), [Reading Systems 3.3](https://www.w3.org/TR/epub-rs-33/), [EPUBCheck latest](https://github.com/w3c/epubcheck/releases/latest).
- [CSS Cascade 5 (CR)](https://www.w3.org/TR/css-cascade-5/), [Media Queries 4 (CR draft)](https://www.w3.org/TR/mediaqueries-4/), [CSS Fonts 4 (draft)](https://www.w3.org/TR/css-fonts-4/), [CSS Values 3 fragment URLs (CR)](https://www.w3.org/TR/css-values-3/#local-urls), [CSS Values 4 fragment URLs (draft)](https://www.w3.org/TR/css-values-4/#local-urls), [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html).
- [EPUB 3.3 resource model](https://www.w3.org/TR/epub-33/#sec-resource-locations): external hyperlinked content is distinct from publication resources; preserve ordinary static hyperlinks under a shared creation and edit policy without fetching them.
- [EPUB Accessibility 1.1](https://www.w3.org/TR/epub-a11y-11/), [techniques](https://www.w3.org/TR/epub-a11y-tech-11/) and [WCAG](https://www.w3.org/WAI/standards-guidelines/wcag/): expose and edit authored facts and discovery metadata using existing contracts. An accessibility conformance claim requires evaluation; EPUBCheck acceptance is not such an evaluation. See [Accessibility](accessibility.md).
- [EPUB 3.3 last modified date](https://www.w3.org/TR/epub-33/#sec-metadata-last-modified): historical EPUB 2 modification dates describe the source publication via a refined [schema:dateModified](https://schema.org/dateModified) property. The validator requires full UTC timestamps even for refined dcterms:modified; the Schema.org property permits dates without an invented time. The new package keeps exactly one current unrefined UTC modification timestamp. No invented time of day is added to historical dates.
- [EPUB 3.3 manifest SVG property](https://www.w3.org/TR/epub-33/#sec-svg): declare inline SVG based on the actual document namespace. If a legal legacy XHTML title is empty, only copy a unique document-level NCX label; ambiguous or missing authored labels require review.
- [DCMI Date Modified](https://www.dublincore.org/specifications/dublin-core/dcmi-terms/terms/modified/) preserves the subject and supplied date.
- Recognize only the supported [XHTML 1.0](https://www.w3.org/TR/xhtml1/dtds.html) and [XHTML 1.1](https://www.w3.org/TR/xhtml11/conformance.html) identifiers with their exact transport aliases. Never fetch external DTDs or resolve untrusted entities.

## Input and storage

- [RFC 8259](https://www.rfc-editor.org/rfc/rfc8259.html), sections 4, 6, 8 and 9: reject duplicate object fields, nonfinite numbers, unpaired surrogate strings and excessive nesting at request and validator-report boundaries.
- [RFC 3986](https://www.rfc-editor.org/rfc/rfc3986.html), section 5.2: validate decoded resource path segments before normalization; a final dot segment denotes a directory rather than a file. Local EPUB resources retain the existing archive-relative safety restrictions.
- [Python 3.15 zipfile](https://docs.python.org/3.15/library/zipfile.html): member lookup and enumeration use documented `getinfo`, `infolist` and `namelist`. Keep explicit raw ZIP-header and original-name checks, which require CPython stream/name metadata, to preserve mimetype and ambiguous-member defenses.
- [Python 3.15 hashlib](https://docs.python.org/3.15/library/hashlib.html#file-hashing): use `file_digest` on staged `BytesIO` streams. Keep bounded streaming reads on ZIP members because the public `ZipFile.open` return type does not guarantee the file-digest protocol; ty rejects that migration. [ZipFile.getinfo](https://docs.python.org/3.15/library/zipfile.html#zipfile.ZipFile.getinfo) provides direct protection-marker lookup without building a full member-name set. Keep archive validation, size limits and raw local-header checks.
- [Python sqlite3](https://docs.python.org/3.15/library/sqlite3.html), [SQLite pragmas](https://www.sqlite.org/pragma.html) and [backup](https://www.sqlite.org/backup.html) govern explicit transactions, STRICT tables, foreign keys, rollback journals and consistent snapshots. See [Drafts](drafts.md).

## Chapter editing and navigation · 2026-12-13

- [lxml element ownership](https://lxml.de/tutorial.html#elements-are-lists) allows moving blocks by appending them to the destination. Preserve the [document type and internal subset](https://lxml.de/apidoc/lxml.etree.html#lxml.etree.DocInfo) when creating a second document. Setting [DocInfo.public_id](https://lxml.de/apidoc/lxml.etree.html#lxml.etree.DocInfo.public_id) to None creates a plain declaration without an external identifier.
- [Python 3.15 dictionary ordering](https://docs.python.org/3.15/builtins/stdtypes.html#mapping-types-dict) places a removed and reinserted key last. Batch reads use this order for bounded eviction within a single request.

- [lxml XPath return values](https://lxml.de/xpathxslt.html#xpath-return-values) can retain their originating tree. Use plain strings for ID sets and keep parsed trees local to the edit.

- [EPUB 3.3 navigation](https://www.w3.org/TR/epub-33/#sec-nav-toc) defines the table of contents. Whole-chapter links in spine order are an editing precondition. Nested fragment links remain separate.
- [lxml traversal](https://lxml.de/apidoc/lxml.etree.html#lxml.etree._Element.iterancestors) keeps the selected TOC in its document context. For NCX ordering, both ID attributes on one element share a position.
- [tinycss2](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html#tinycss2.parse_blocks_contents) distinguishes declarations from nested blocks. Inspect original tokens when rewriting URLs and retain comments and whitespace.

## Toolchain and reference scans · 2026-12-13

- 2026-12-14. Declare the project license in [project.license-files](https://packaging.python.org/en/latest/specifications/pyproject-toml/#license-files) and verify that [uv_build](https://docs.astral.sh/uv/concepts/build-backend/) includes the file in both distributions.
- [uv 0.13.15](https://github.com/astral-sh/uv/releases/tag/0.13.15) includes CPython 3.15.3 in its managed downloads. Use the bundled catalog and pin the matching [uv_build backend](https://docs.astral.sh/uv/concepts/build-backend/).
- During [lxml traversal](https://lxml.de/apidoc/lxml.etree.html#lxml.etree._Element.iter), reuse the namespace and local name for consecutive identical expanded tags. Inspect attributes and style content on every element.

## Python 3.15.3 review · 2026-12-12

- [Python 3.15 changes](https://docs.python.org/3.15/whatsnew/3.15.html) cover unpacking comprehensions, immutable lookup tables and sentinels. An omitted operation selects the default request schema. Explicit null is invalid.
- [JSON decoding](https://docs.python.org/3.15/library/json.html) uses array_hook and object_pairs_hook to check each container as it is built. Reject repeated keys, lone surrogates and nonfinite numbers. Keep arrays as lists for strict [Pydantic models](https://docs.pydantic.dev/latest/concepts/models/). Use [TypedDict](https://docs.python.org/3.15/library/typing.html#typing.TypedDict) for static internal records.
- [lxml elements](https://lxml.de/tutorial.html) support child slicing for chapter splits. [XPath](https://lxml.de/xpathxslt.html) checks document-wide base declarations before reference traversal.
- Use [tracing](https://docs.python.org/3.15/library/profiling.html) for CPU attribution and Memray for allocations. Keep [lazy imports](https://docs.python.org/3.15/reference/simple_stmts.html#the-import-statement) explicit. Evaluate [free threading](https://docs.python.org/3.15/howto/free-threading-python.html) only with measured parallel workloads and compatible extensions.
- [Locked sync](https://docs.astral.sh/uv/concepts/projects/sync/) rejects stale dependency resolutions before development or testing.
- Reference scanning uses [lxml element iteration and attributes](https://lxml.de/apidoc/lxml.etree.html#lxml.etree._Element.iter) with a wildcard for elements across namespaces. Check processing instructions separately. A [compiled pattern](https://docs.python.org/3.15/library/re.html#re.Pattern.search) rejects ASCII controls, DEL and literal spaces in raw links. Decoded paths allow escaped spaces.
- Keep conditional field policies in immutable [Pydantic class variables](https://docs.pydantic.dev/latest/concepts/models/#class-variables) shared by schema generation and validation.
- [lxml tree traversal](https://lxml.de/apidoc/lxml.etree.html#lxml.etree._Element.itersiblings) counts element siblings only. Use [plain XPath strings](https://lxml.de/xpathxslt.html#xpath-return-values) for ID comparisons and [tree serialization](https://lxml.de/apidoc/lxml.etree.html#lxml.etree.tostring) after viewport edits. Preserve original XHTML bytes for unchanged publication inputs.
- Draft integrity checks run [foreign key checks](https://www.sqlite.org/pragma.html#pragma_foreign_key_check) before a [left join](https://www.sqlite.org/lang_select.html#determination_of_input_data_from_clause_processing) from resources to chapters. This retains orphan XHTML resources for explicit rejection.

## Dependency APIs

Reviewed 2026-12-12 against the direct dependencies and tools in the [local environment](environment.md).

| Component | Current usage |
| --- | --- |
| [Python 3.15](https://docs.python.org/3.15/reference/simple_stmts.html#the-import-statement) | Lazy imports defer editor, CSS selector and font libraries until needed. Discovery can run without loading editors. |
| [Pydantic](https://docs.pydantic.dev/latest/migration/) | Use model_validate, model_dump, model_json_schema and TypeAdapter for unions. Read field definitions on classes. Type schema hooks with [CoreSchema](https://docs.pydantic.dev/latest/api/pydantic_core_schema/) and GetJsonSchemaHandler. Keep duplicate-key and numeric guards before validation. |
| [Typer](https://typer.tiangolo.com/tutorial/arguments/optional/) | Declare typed command parameters with Python defaults and union annotations. Preserve structured JSON errors. |
| [lxml](https://lxml.de/parsing.html) | Configure XMLParser explicitly with network, DTD loading, entity substitution, recovery and huge-tree mode disabled. |
| [tinycss2](https://doc.courtbouillon.org/tinycss2/stable/api_reference.html) | Parse nested blocks with parse_blocks_contents. Reject context-inappropriate nodes while retaining raw token positions. |
| [cssselect2](https://doc.courtbouillon.org/cssselect2/stable/api_reference.html) | Compile selector lists with explicit namespaces and use ElementWrapper.from_xml_root for static XHTML matching. |
| [FontTools](https://fonttools.readthedocs.io/en/latest/ttLib/ttFont.html) and [Brotli](https://github.com/google/brotli/blob/master/python/brotli.py) | Open TTFont lazily inside a context manager. Require an accepted fsType in the [OS/2 table](https://fonttools.readthedocs.io/en/latest/ttLib/tables/O_S_2f_2.html) before embedding. FontTools handles WOFF2 compression through Brotli. |
| [Pillow](https://pillow.readthedocs.io/en/stable/deprecations.html) | Verify images before reopening and decoding. Use Image.Resampling.LANCZOS for resizing. |
| [pytest](https://docs.pytest.org/en/stable/reference/customize.html) and [Hypothesis](https://hypothesis.readthedocs.io/en/latest/reference/api.html) | Use native TOML, strict collection and deterministic generated examples. Deprecation and future warnings fail tests. |
| [jsonschema](https://python-jsonschema.readthedocs.io/en/stable/validate/) | Check generated schemas once per fixture and reuse Draft202012Validator for instance comparisons. |
| [Ruff](https://docs.astral.sh/ruff/configuration/) and [ty](https://docs.astral.sh/ty/reference/configuration/) | Check Python syntax, formatting and types against the declared Python floor. |
| [uv](https://docs.astral.sh/uv/concepts/projects/sync/) and [uv_build](https://docs.astral.sh/uv/concepts/build-backend/) | Use a project-local environment and the matching build backend. Test both built distributions. |
| [Memray](https://bloomberg.github.io/memray/run.html) | Run the selected pytest workload as a module. See [performance checks](../tests/README.md#performance-checks). |
| [Java](https://docs.oracle.com/en/java/javase/27/docs/specs/man/java.html) and [EPUBCheck](https://www.w3.org/publishing/epubcheck/docs/cli/) | Use the official CLI and check the reported version, exit status and JSON diagnostics before publication. |
