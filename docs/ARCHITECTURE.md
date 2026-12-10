# Architecture

EPUBKit is a synchronous, agent-first modular monolith. JSON contracts define the public interface; native EPUB resources define publication content. SQLite is limited to new-book drafts.

## Layout

```text
src/epubkit/
├── book/
├── draft/
├── models/
├── publication/
└── tools/
    ├── content/
    ├── css/
    ├── fonts/
    └── resources/
```

| Component | Responsibility |
| --- | --- |
| `cli.py` | Six commands, JSON dispatch and errors |
| `engine.py` | Inspection, query routing and schema discovery |
| `models/` | Shared strict edit, query, publication and result contracts |
| `book/` | ZIP limits, staged archive, OPF/XML and URI primitives |
| `transaction.py` | Ordered existing-book edits and staged resource flushes |
| `draft/` | Contracts, SQLite storage, native edits, snapshots and service |
| `tools/` | Content, chapters, CSS, fonts, assets, references, metadata, navigation and migration |
| `publication/` | Creation, export and atomic publication |
| `preview.py` | Digest-bound approval, expiry and recovery |
| `validation.py` | EPUBCheck invocation and existing-error comparison |
| `runtime.py` | Environment readiness and smoke test |

## Execution

```mermaid
flowchart TD
    A[Agent] --> B[CLI and contracts]
    B --> C[Queries]
    B --> D[Existing-book edits]
    B --> E[Draft service]
    C --> F[Native resources]
    D --> F
    E --> F
    E --> M[(SQLite workspace)]
    E -->|Publish| H[Publication builder]
    B -->|Create| H
    B --> N[Document export]
    D -->|Changed| G[Candidate EPUB]
    H --> G
    G --> I{Review requested?}
    I -->|Yes| J[Prepared preview]
    J -->|Approve| K[EPUBCheck]
    I -->|No| K
    K -->|Accepted or authorized baseline exception| L[Atomic publication]
```

Existing-book edits use an archive overlay with explicit additions, renames and deletions. Resource-level operations see earlier staged changes; dirty XML/CSS is flushed before dependent operations. Consecutive text edits can bind the digest of an earlier edit of the same slot. Native EPUB and Draft share document-operation dispatch and binding initialization. The EPUB transaction releases parsed resources during its existing flush boundaries; the archive byte limit is not a process-memory guarantee. Read-only query batches reuse bounded document caches and group reference pages by target; caches do not cross transactions. Final publication writes the candidate once; unchanged EPUB 3 edits return without publication. Document export is a separate non-EPUB output path. EPUB 2 migration runs after source-located edits.

Draft edits persist XHTML, CSS and asset bytes in a revision-bound SQLite transaction. Reference queries and structural edits reuse publication resources in a bounded in-memory archive. Large structural snapshots retain a temporary ZIP fallback. Publication uses the same builder and validation boundary. See [SQLite](SQLite.md).

## Boundaries

- Lower-level archive, XML, URI and contract helpers do not depend on application dispatch.
- CSS syntax, reference scanning and font range parsing are independent of higher-level editors.
- Publication owns output validation, input rechecking and atomic filesystem operations.
- Explicit requests determine all semantic edits. Static diagnostics are conservative; no reader simulation.

## Verification

Linux and macOS each run the complete suite once against the latest stable EPUBCheck (minimum 5.4.0). Linux also runs independent static checks and paired synthetic performance benchmarks. Public sample benchmarks run automatically on relevant main-branch changes.

Architecture regression tests enforce selected dependency boundaries and operation discovery. See [benchmarks](../benchmarks/README.md) for commit-specific evidence.

The native editing layers must not depend on SQLite or draft persistence. Architecture tests enforce this boundary, with CLI and engine discovery as explicit integration entry points. Draft services may reuse native EPUB operations. Query discovery supports an exact kind alongside operation and category discovery. Compact results retain populated lists and explicit empty result fields. Operation contracts, query limits and runtime guards are authoritative; [domain references](../references/tools.md) explain semantics that types cannot express.
