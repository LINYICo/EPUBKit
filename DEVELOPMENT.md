# EPUBKit development

## Blood development resources

The installed skill includes references, examples and API signatures. Use `.agents/docs/blood/guide/` for offline language guides and `.agents/docs/blood/migrations/` for upgrade notes and API changes. Treat these links as read-only. Keep them under `.agents/` so Blood skips them during package discovery.

On a fresh checkout with Blood installed, create the local links from the project root. They follow `blood update` through the default toolchain. Keep machine-specific paths out of Git and the EPUBKit archive.

```sh
(
  set -eu
  root="${BLOOD_HOME:-$HOME/.blood}/default"
  test -r "$root/share/skill/SKILL.md"
  test -r "$root/share/guide/upgrading.md"
  test -r "$root/share/migrations/UPGRADE.md"
  mkdir -p .agents/skills .agents/docs/blood
  link_blood_resource() {
    if test -L "$2"; then
      test "$(readlink "$2")" = "$root/$1"
    else
      test ! -e "$2"
      ln -s "$root/$1" "$2"
    fi
  }
  link_blood_resource share/skill .agents/skills/blood
  link_blood_resource README.md .agents/docs/blood/README.md
  link_blood_resource share/guide .agents/docs/blood/guide
  link_blood_resource share/migrations .agents/docs/blood/migrations
)
```

Before development, compare `.agents/skills/blood/.version` with `toolchain` in `package.blood`. If they differ, read the matching `share/skill`, `share/guide` and `share/migrations` under `${BLOOD_HOME:-$HOME/.blood}/toolchains/v<version>` for the pinned project. During an approved upgrade, verify the new pin, skill version and official package lock refs agree before testing.

For trusted older checkouts, follow the installed migration notes before changing the pin. Preview the cumulative rewrite from the original version.

## Source layout

Blood discovers nested sources in one `epubkit` namespace. Keep `package.blood` and `package.lock` at the root and run commands from there.

| Directory | Responsibility |
| --- | --- |
| [src/agent](src/agent) | Standard streams, request routing, inspection and queries |
| [src/publication](src/publication) | ZIP safety, package loading, archive paths and manifest indexes |
| [src/analysis](src/analysis) | XML, CSS, binary headers, link resolution and review findings |
| [src/editing](src/editing) | Guarded edit plans, value checks, structural sites and assets |
| [src/candidate](src/candidate) | Migration, navigation, repacking, staging, validation and safe save-as |
| `tests/` (source checkout) | Shared books and request helpers in `fixtures.blood`, plus native regression tests |

## Candidate checks

Compare compressed payloads with the generated ZIP before releasing the source archive. Keep entry metadata and byte ranges for verification after reopening. Decode changed entries and compare them with the proposed bytes.

Reuse a parsed OPF only after verifying the reopened archive entries, the container root path and the replacement digest. A rename rewrites hrefs after the initial parse, so read the final OPF again. During a rename, release each source document and its anchors after checking it. Resolve cross-document links against the complete candidate index.

## Compare inspection performance

Build the baseline and revision with the same pinned toolchain outside the checkout. Use the current regression pair and identical `book.inspect` requests with `fingerprint_source` enabled. Measure `summary` and `full` separately.

Warm up both binaries once per case. Alternate their order for nine measured runs each. Time process start through stdout completion. Verify the source SHA-256 before and after each run outside the timed interval. Compare medians on the same host. Keep measurements local.

Compare report fields and issue totals. For upgrades, reuse the same modification time and guards and compare candidate archive digests. Investigate unexpected differences before interpreting timings.

## Package the skill

Run from a reviewed commit with a clean working tree. Extract to a temporary directory, compare the files with the commit and repeat discovery from the extracted folder.

```sh
git archive --format=zip --prefix=epubkit/ -o epubkit.zip HEAD -- LICENSE README.md SKILL.md package.blood package.lock src references
```

## GitHub releases

Use the bare version as the title (for example, `0.2.0` for tag `v0.2.0`). Group short, user-visible changes under headings such as `Added`, `Changed` and `Fixed`. Omit empty sections and footer links. Verify requirements against the tagged files before publishing.
