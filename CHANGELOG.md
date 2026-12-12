# Changelog

## Unreleased

- Reject duplicate keys, invalid Unicode and nonfinite numbers consistently in JSON input, including chapters, preview manifests and Draft history.
- Share CSS queries and node transfer checks across editing paths. Use XPath to check base declarations before scanning references.
- Commit the uv lock file and use locked local installs.

- Develop and validate locally, then sync verified commits to GitHub.
- Organize regression tests by behavior. Check distribution contents, migration fidelity and SQLite storage policy in the local suite.
- Load CSS and font libraries on demand. Use native pytest configuration and deterministic property tests.
