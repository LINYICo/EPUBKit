# EPUBKit development

Work locally on `main`. Contact remotes or publish only on explicit request.

- Read `.agents/skills/blood/SKILL.md` before Blood work. Match its `.version` to `package.blood`. See [development resources](DEVELOPMENT.md#blood-development-resources) for setup, mismatches and upgrades. Treat the links as read-only.
- Ask before installing, upgrading or adding dependencies. Use the pinned Blood toolchain, standard library and official packages only. Keep host capabilities minimal.
- Ship an agent skill with Blood source and the lock file. No GUI, user CLI, daemon, MCP server, Python runtime, project FFI or third-party packages.
- Implement demonstrated EPUB behavior only. Keep one implementation per responsibility. Write no code comments.
- Leave editorial, layout and compatibility decisions to the agent. Treat book data as untrusted. Preserve originals and unsupported legal resources.
- Write EPUB 3.3 only. Require guarded previews for high-risk changes and the latest stable official EPUBCheck before publication. Only explicit candidate operations may stage or save a reviewed book. Never overwrite an existing destination, even when asked to replace a file. Obtain explicit approval for any overwrite outside that boundary.

## Verify

Run `blood --frozen test --engine native` during development. Finish with `blood --frozen check`, `blood --frozen lint`, the [stdin smoke test](README.md#install) and `git diff --cached --check`. Keep synthetic edge cases. Follow the [packaging procedure](DEVELOPMENT.md#package-the-skill) for distribution.

## Local book regression

Use real books only on request. Each development round, rank the ten top-level originals by size. Pair largest with smallest and continue inward through five pairs, then repeat. Run one pair per round and compare SHA-256 before and after each run. Record the pair number in the local commit message. Keep book names, paths, samples, reports and build outputs out of Git.
