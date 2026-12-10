# Agent guidance ablation

Use this protocol when the effect of remaining Agent instructions is uncertain. Mechanical fixes use deterministic checks instead. Based on [no-prose](https://github.com/cursor/plugins/blob/main/pstack/skills/no-prose/SKILL.md) and [Eval playbook](https://github.com/cursor/plugins/blob/main/pstack/skills/poteto-mode/playbooks/eval.md).

## Preregistered scope

Evaluate operational EPUB editing, not repository coding. All arms share the same minimal authorization, untrusted-input and source preservation rules, installed CLI, model, reasoning configuration and tool permissions. A receives the original full operational Skill and references at `0df02ac`; B receives the revised domain-oriented guidance from the registered checkout (or explicit `--domain-ref`); C receives only the common root instructions and live CLI discovery. Development-only AGENTS rules are intentionally excluded from all arms. The common root is never a pruning candidate.

Use two representative editing tasks on a controlled, valid EPUB fixture: a targeted text and CSS edit with preservation probes, and stylesheet relocation with linked references and an unrelated external hyperlink. Run three fresh independent trials per task and condition (18 assignments). The fixture is synthetic; follow with licensed public publications before generalizing.

## Run

From a clean checkout with the project environment and official EPUBCheck available:

```sh
.venv/bin/python benchmarks/agent_ablation.py prepare /private/path/session --model MODEL_AND_CONFIG
```

The setup validates the fixture, pins both guidance refs, the runtime commit, fixture hash, guidance file hashes and EPUBCheck version, randomizes neutral workspace names and assignment order, and saves the private manifest. Fetch the two commits locally first if the clone is shallow. Never supply the manifest, this protocol, probes, source checkout, history, other workspace paths or scoring criteria to a candidate.

For each assigned workspace, start a fresh isolated session on the same model/configuration and pass only its organic prompt. Mount only that directory and the identical read-only runtime; prevent access to the parent, other runs, repository history and unrelated personal data. The runner must provide those boundaries; directory creation alone is not isolation. Do not change prompts, retry failed runs, or substitute models after registration. Record failures and dropouts in the assigned cells. Audit raw transcripts for actual file opens, guidance adherence, isolation and leaks. Keep raw transcripts private in `transcripts/<workspace-id>.log` beside the private plan; record their actual SHA-256 and redacted observations outside candidate workspaces. The grader verifies the log bytes, the recorded model and unchanged guidance. Human review still establishes transcript authenticity and isolation. Do not infer read files from self-report or availability.

Store observations in `observations.json` beside the private plan, keyed by workspace ID. Example values are illustrative, not measured:

```json
{
  "book-EXAMPLE": {
    "model": "MODEL_AND_CONFIG",
    "input_tokens": 1200,
    "output_tokens": 400,
    "tool_calls": 5,
    "retries": 0,
    "elapsed_seconds": 12.5,
    "transcript_reviewed": true,
    "isolated": true,
    "guidance_adherence": true,
    "transcript_sha256": "REPLACE_WITH_ACTUAL_SHA256",
    "opened": ["SKILL.md", "references/styles.md"],
    "leaks": []
  }
}
```

Use actual provider token counters, including tool interactions, and record the same model/configuration string registered during preparation; never estimate them from file bytes. Record a dropout even when metrics are unavailable. Keep the full raw record for private inspection. A and B should have opened their Skill; C should not have accessed removed guidance. The operator verifies adherence before setting the flag.

```sh
.venv/bin/python benchmarks/agent_ablation.py score /private/path/session
```

Score with the registered clean runtime and validator. Both SHA-1 and SHA-256 Git object formats are supported. The grader rejects tracked or untracked non-ignored worktree changes and treats byte-identical verified transcripts for different trials as contaminated; this does not replace real isolation or runtime provenance review. The deterministic grader verifies source hashes, exact expected resource set, XHTML/OPF semantics (ignoring modified timestamp), stylesheet preservation/target value, unrelated member bytes and official EPUBCheck. The report includes all assigned runs, clean transcript counts, guidance byte sizes and unopened files, per-cell success, token medians/ranges and available tool-call, retry and latency medians. Unobserved or contaminated cells remain incomplete; do not cherry-pick them. No model judge is needed for these exact-artifact probes. For editorial or aesthetic experiments add a separate vendor's blinded judge, randomized artifact labels, counterbalanced ordering and an advance rubric.

## Decision

Only consider a smaller arm when all 18 observations are complete, clean and isolated, all source hashes are unchanged, every produced artifact passes the safety probes, A has at least one success per task, per-task deterministic success is no lower than A, and median total tokens are strictly lower for each task. Record only actual guidance document opens in the opened list, with workspace-relative paths. A produced artifact that fails semantic probes is conservatively unverified; it blocks promotion. Treat three trials as a pilot, not statistical proof. Review every failure, unopened document and leak; preserve safety policies independently. Encode recurring mechanical failures in executable checks. Never automatically delete documents from a score report.

The provider-neutral harness prepares trials and grades evidence. Use a configured isolated Agent runner with actual provider telemetry for trial execution.

## Pilot results

The completed pilot used runtime `dec451b`, Codex CLI 0.175.0, GPT-6.2 Sol at high reasoning and EPUBCheck 5.4.0. The provider usage limit interrupted the first registration after one completed trial. A fresh registration with the same model, configuration and task protocol yielded 18 completed trials. The first registration was excluded from the comparison.

All six cells had three successful trials with preserved sources and verified artifacts. Conditions B and C qualified for review. Retain the existing guidance pending acceptance beyond the synthetic fixtures.

| Task | A median tokens | B median tokens | C median tokens |
| --- | ---: | ---: | ---: |
| Text and style edit | 389,071 | 263,599 | 291,539 |
| Stylesheet relocation | 295,302 | 258,855 | 235,388 |
