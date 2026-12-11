# P5 isolated stdio runtime experiment

This is a local, sequential benchmark prototype, not an installed command, production service, sandbox, MCP implementation or authentication boundary. It must be used only by trusted callers in a dedicated workspace under the same OS permissions as the CLI. Do not expose it over a network or share a process between users.

```sh
.venv/bin/python -m benchmarks.stdio_runtime /absolute/path/to/workspace
```

Each newline-terminated JSON request has a string id, command (query or execute), request (the existing CLI request object), and optional compact boolean. The reply has id, exit_code and result containing the complete ordinary CLI JSON response, including errors. The process exits on EOF, oversized or truncated frames. Duplicate JSON fields and nonfinite constants are rejected. Only workspace-local EPUB or Draft filenames are accepted; symlinks and parent paths are refused. This is a conservative input restriction, not a defense against hostile local filesystem races or hard links.

The prototype uses the existing CLI query and execute dispatchers, including the same guards, official validator and atomic publication. Supported writes are metadata.replace and its explicit preview actions. A preview action must match the output name, token and manifest digest of a preview created by the same process. At most 128 outstanding approvals are retained. After a restart use the ordinary CLI to inspect, abort or commit a previously prepared preview; the experimental process does not adopt external approvals. Draft writes, creation, arbitrary filesystem resources, export, concurrent requests, cross-workspace caching and MCP are deliberately outside this experiment.

Use one process per independent workspace. Each call reopens current resources; no open EPUB or Draft handle is shared between calls. Measure actual full-response equivalence, source changes, stale digest/revision failures, output conflicts, preview expiry and restart behavior before expanding the scope. Compare the complete response and outputs against the independent CLI, allowing only explicitly registered nondeterministic fields. Separate read latency from strict publication time. Agent and token experiments remain paused until the user's local environment is available.
