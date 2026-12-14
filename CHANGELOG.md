# Changelog

## Unreleased

- Share operation validation, text bindings and error reporting across Draft and EPUB edits. Reuse one parsed chapter for adjacent text, attribute and inline style edits in Draft.
- Include the project license in the wheel and source distribution.

- Reuse the XHTML manifest and requested member digests within each query batch. Keep interleaved reference pages in request order.
- Release raw Draft chapter bytes after parsing, verify resource path keys on read and check the previous digest when writing native edits.
- Share candidate checks and publication results across creation, edits and preview commits.

- Hash XHTML and metadata nodes directly as UTF-8 bytes. Share node guards and attribute writes across XHTML and inline CSS edits.
- Reuse the current external stylesheet digest between edits. Keep reference queries separate from the mutually exclusive resource, anchor and relocation rewrites.

- Count and rename ID selectors in the `of` lists of `:nth-child()` and `:nth-last-child()`. Reject out-of-range Draft page offsets at input validation.
- Share chapter imports across creation, editing and Draft. Check transaction dispatch for missing operation types.

- Stream Draft snapshots and candidate EPUBs one resource at a time. Write large ZIP members in bounded chunks and release staged bytes before checking the candidate.
- Share rename validation and CSS scope analysis across reference operations. Keep both snapshot digest checks and the final scan for structural edits.

- Move body blocks into the new chapter during a split. Preserve document declarations, namespace bindings and whitespace without copying the full chapter.
- Keep only reusable XHTML documents in the bounded batch cache. Skip the second reference scan for CSS pseudo-classes without ID selectors and preserve reference pagination.

- Scan filtered references once when no scoped external ID selectors need resolution. Track only documents with conflicting anchor IDs across linked and imported stylesheets.
- Reuse open chapter and navigation trees during reference checks. Serialize edited trees after relocation and preserve nested navigation links across chapter directories.

- Share spine and primary link checks across chapter edits, reuse the selected navigation list, and validate both NAV and NCX against the same reading order.
- Consolidate resource and anchor rename checks, CSS reference traversal, and XML node edits. Report the same operation schemas for EPUB and Draft clients as before.

- Require uv 0.13.15 or later and use its managed Python 3.15.3 catalog. Build with uv_build 0.13.15.
- Reuse unchanged reflowable XHTML validation within one Draft structural edit. Share navigation target checks and chapter path rebasing. Reduce repeated XML tag parsing during reference scans.

- Keep Draft dependencies out of ordinary publication dispatch. Share edit preconditions and XML ID checks across editing paths.
- Parse fixed-layout XHTML once during Draft insertion and reuse the validated document for viewport edits.
- Build cover and chapter navigation through the same page writer. Verify Draft chapter associations and cover metadata during the resource scan.

- Precompute reference page bounds and share URI character checks across navigation, metadata, migration and scanning.
- Share stale-target recovery details across Draft and EPUB edits. Keep operation field policies immutable.

- Reject duplicate keys, invalid Unicode and nonfinite numbers consistently in JSON input, including chapters, preview manifests and Draft history.
- Share CSS queries and node transfer checks across editing paths. Use XPath to check base declarations before scanning references.
- Commit the uv lock file and use locked local installs.

- Develop and validate locally, then sync verified commits to GitHub.
- Organize regression tests by behavior. Check distribution contents, migration fidelity and SQLite storage policy in the local suite.
- Load CSS and font libraries on demand. Use native pytest configuration and deterministic property tests.
