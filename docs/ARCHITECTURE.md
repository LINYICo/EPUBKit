# Architecture

EPUBKit is a synchronous, agent-first modular monolith. Strict JSON contracts define the public interface; native EPUB resources define publication content. SQLite is used for persistent new-book drafts.

## Components

| Component | Responsibility |
| --- | --- |
| [CLI](../src/epubkit/cli.py) | Six commands, request parsing, JSON results and error reporting |
| [Engine](../src/epubkit/engine.py) | Inspection, native query routing and schema discovery |
| [Models](../src/epubkit/models) | Strict Pydantic edit, query, publication and result contracts |
| [Book](../src/epubkit/book) | Archive limits and overlays, OPF/XML and URI primitives |
| [Tools](../src/epubkit/tools) | Native content, structure, CSS, font, resource, metadata, navigation and migration operations |
| [Transaction](../src/epubkit/transaction.py) | Ordered existing-book edits, staged preconditions and resource flushes |
| [Draft](../src/epubkit/draft) | SQLite storage, revision-bound editing, native queries, snapshots and services |
| [Publication](../src/epubkit/publication) | EPUB creation, document export and atomic output |
| [Preview](../src/epubkit/preview.py) | Digest-bound review, expiry and recovery |
| [Validation](../src/epubkit/validation.py) | Official EPUBCheck and authorized baseline diagnostic comparison |
| [Runtime](../src/epubkit/runtime.py) | Environment readiness and smoke verification |

## Execution model

```mermaid
flowchart TD
    A[Agent or CLI caller] --> B[CLI and strict contracts]
    B --> Q[Read-only queries]
    B --> T[Existing EPUB transaction]
    B --> D[Draft service]
    B --> H[Publication builder]
    B --> E[Document export]
    Q --> N[Native resource operations]
    T --> N
    D --> N
    D --> S[(SQLite workspace)]
    D -->|Publish revision| H
    T -->|Changed candidate| C[Candidate EPUB]
    H --> C
    C --> R{Prepare for review?}
    R -->|Yes| P[Digest-bound preview]
    P -->|Approved commit| V[EPUBCheck]
    R -->|No| V
    V -->|Accepted or authorized baseline exception| O[Atomic publication]
```

### Queries and contracts

Inspection and queries are read-only. Batches share one verified archive, reuse bounded parsed-document caches and group same-target reference pages. Caches do not cross transactions. Compact output retains populated lists, explicit empty results, coverage and pagination. Exact query discovery selects the schema without changing the untagged native request envelope. Schema constraints and runtime validation jointly enforce the request contract.

### Existing EPUB transactions

The transaction stages edits in an archive overlay before querying the staged book or building a publication candidate. Operations execute in order and see preceding staged changes. Each flush writes changed XML and CSS into the overlay and releases parsed resources. The archive byte limit does not bound total process memory.

Consecutive text edits can bind a previous digest for the same resource, element path and slot. Native EPUB and Draft share document dispatch and digest-binding initialization. Unchanged EPUB 3 edits return without publishing or validating. Supported EPUB 2 migration runs after source-located edits. Changed candidates are materialized once per publication attempt.

### Drafts and creation

Draft edits persist native XHTML, CSS and assets in a revision-bound SQLite transaction. Draft reference queries and structural operations reuse publication resources in bounded in-memory snapshots, with a temporary ZIP fallback for large structural snapshots. Draft publication and direct creation use the shared builder and validation boundary. See [SQLite workspace](SQLite.md).

Document export is a separate non-EPUB output path.

### Publication and safety

Publication rechecks source, destination and candidate identities and digests before atomic output. High-risk edits may be prepared for review; approval is bound to the candidate and its inputs. The original is preserved unless an exact-digest overwrite is explicitly authorized. EPUB 3.3 is the write target. The latest stable EPUBCheck is required, subject to the narrow, explicitly authorized same-version baseline exception. Validation alone does not prove EPUB 3.3 conformance or reader appearance.

## Dependency boundaries

- Archive, XML, URI and contract helpers do not depend on application dispatch.
- Native editing layers do not import SQLite or draft persistence; Draft may reuse native operations.
- CLI and engine discovery are explicit integration entry points.
- CSS syntax and reference scanning remain independent of higher-level editors.
- Publication owns output validation, input rechecking and atomic filesystem operations.
- The Agent makes semantic and editorial decisions. Static diagnostics describe authored facts without simulating reader behavior.

## Verification

[Architecture tests](../tests/test_architecture.py) enforce selected import boundaries, operation discovery and schema/runtime consistency; negative probes demonstrate persistence-boundary enforcement. Tests also check production source comments, instruction links and documented operation names against live discovery. Regression tests cover source preservation, guards, rollback and publication. Both macOS and Linux run the complete suite with official EPUBCheck. Linux also runs static checks. Paired synthetic profiles and public EPUB benchmarks run on demand. Users and agents evaluate compatibility against their own publications. See [benchmarks](../benchmarks/README.md) for commit-specific measurements and the [tool reference](../references/tools.md) for domain semantics.
