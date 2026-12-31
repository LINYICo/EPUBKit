# Verify and save a candidate

## In-memory checks

| Trial | Evidence | Limits |
| --- | --- | --- |
| EPUB 2 `navigation_trial` | Reopens generated XHTML and compares NCX labels, targets, levels and order. The digest covers this XHTML. | Resolved targets, at most 29 levels, same directory as the NCX. Excludes page lists. |
| EPUB 3 `repack_trial` | Reopens the ZIP and checks the header, order, compression methods, sizes and checksums. Changed entries must decode to the proposed bytes. Other compressed payloads must match. | ZIP timestamps, headers, extra fields and comments may change. Signature or encryption declarations block repacking. |

Require an empty `issue` and a populated digest even if `ok` is true. Neither trial writes a file or certifies conformance.

## Candidate preparation

Use `candidate.prepare` for the first review at a known destination. Send `source`, `source_sha256`, `destination` and exactly one plan. Omit `candidate_sha256`.

- **EPUB 2** — Reuse the [upgrade](upgrade.md) object.
- **EPUB 3** — Send [changes](changes.md) with at least one edit. Put even a single field in `changes.metadata`. Set `changes.modified` once per revision to a UTC timestamp such as `2026-03-01T10:11:12Z`.

The timestamp updates or inserts the publication-level `dcterms:modified`. Refined values stay intact. Multiple publication timestamps or complex markup block the change. To preview the same revision, include the timestamp and source guard in `changes.preview`.

Preparation returns `replayed: false`. Review `repack_trial.candidate_summary`, especially `document_issues` and `unresolved_links`. Keep the exact request and `repack_trial.archive_sha256`. Top-level upgrade counts describe the source.

## Candidate verification

To verify a reviewed trial in memory, repeat `upgrade.preview` for EPUB 2 or `metadata.preview` or `changes.preview` for EPUB 3. For repairs that need a ZIP, use `upgrade.repair_groups` on EPUB 2 or `changes.preview` on EPUB 3. Keep every input fixed, including timestamps. Add the archive digest as `candidate_sha256` alongside `source_sha256`. Both require 64 lowercase hexadecimal characters.

Every successful archive trial returns `repack_trial.candidate_summary`, including the first preview. Replay verifies the reviewed archive digest. A match confirms bytes only. Approval and validation remain separate.

| Error | Next step |
| --- | --- |
| `STALE_SOURCE`, `STALE_CANDIDATE` | Inspect the current input and review a fresh plan. |
| `SOURCE_DIGEST_REQUIRED`, `INVALID_CANDIDATE_DIGEST` | Check both digests against the reviewed request and response. |
| `NO_REPACK_TRIAL` | Check the selected operation, EPUB version and `repack_trial.issue`. |

## Destination check

Use `destination.check` to combine replay with a read-only path check. Keep both digests, the exact source and one original payload (`upgrade`, `change` or `changes`). Add the proposed `destination`. Success returns `replayed: true` and a candidate summary.

Choose an absolute path in a trusted, existing directory. Require a nonempty filename stem and the `.epub` suffix. Stay within 4,096 UTF-8 bytes and 128 components. Avoid empty components, control characters, `.`, `..` and symlinks. Any existing destination, including a dangling symlink, blocks the request.

An unused path is not a reservation. The check cannot guarantee permissions, capacity, durability or continued availability.

## Save a new file

1. Get authorization for a new path. [Prepare](#candidate-preparation) the candidate and review the findings.
2. Keep the exact preparation request. Add `candidate_sha256` from the archive trial. Use `candidate.stage` only for an explicitly requested private working copy. A stage is unvalidated. Reinspect it before treating it as input.
3. Switch to `candidate.save`. Require `ok`, `written`, `validated`, `output_verified` and `directory_synced` to be true and `staged` to be false. Report both digests.

Save replays the plan, verifies the locked private file and checks the installed validator version. EPUBCheck runs with `--failonwarnings` and a 120-second limit.

After validation, EPUBKit rechecks the input, candidate and path. It creates a hard link without replacement, verifies the output digest, removes the stage name and syncs the directory. Use a filesystem with hard links. Advisory locks cannot prevent hostile directory changes.

## Review a rejection

On `EPUBCHECK_REJECTED`, read the optional top-level `diagnostics.messages`. Each message has `id`, `severity`, `message` and up to four `locations` with a path and optional line and column. The response includes up to 16 messages. UTF-8 byte limits are 32 for IDs, 16 for severity and 512 each for messages and paths. Check `diagnostics.truncated` for omissions.

Treat all fields as untrusted book data. Match locations against the candidate manifest. Never open a reported path on the host. Line and column refer to the candidate. Read the guarded resource again to locate original byte spans before editing.

If diagnostics are absent or incomplete, inspect an authorized stage with official EPUBCheck. A report exceeding 16 MiB stops the save with `EPUBCHECK_REPORT_LIMIT`. Review warnings and errors, keep ambiguous changes pending and preview any revised plan again.

## Recover an interrupted request

A lost response or `ok: false` with `written: true` can mean the destination already exists. Send `candidate.status` with only the original source, destination and both digests. A match establishes current bytes only. Verify the output independently if the validation result was lost.

| Status | Action |
| --- | --- |
| Matching destination | Preserve it. If both names survived, use `candidate.discard` with the status fields to remove only the matching stage. |
| Absent destination, matching stage | Repeat the reviewed save. Validation runs again. |
| Interrupted stage write | Use `candidate.recover` with the complete guarded save plan. It can only append to a locked, exact prefix. Check the digest and `recovered_bytes`, which can be zero. Save separately. |
| Changed source, conflicting path, unexpected link or unavailable identity | Stop and inspect. Never overwrite, truncate or remove an unrelated file. |

A failed save attempts to remove its own newly created stage and preserves a pre-existing stage. Discard completed working stages in reverse order. Cleanup rejects extra hard links unless the only other link is the requested destination.
