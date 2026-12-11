# Feature ablation

The pilot completed on runtime `dec451b`. Public operations remain available. This protocol supplements the instruction ablation.

## Conditions

Pin the same clean runtime commit, model, reasoning configuration, EPUBCheck version, guidance, fixtures and task prompts. The control arm can discover and invoke all current query operations. In the candidate arm, restrict discovery and invocation of one specialized query at a time through the isolated runner, not by deleting code or changing publication guards. Denied calls are recorded and the Agent can compose permitted native facts. Keep other tools and safety checks identical. Do not permit bypasses through batch queries, staged queries or direct library calls in the candidate arm; the runner must enforce the same restriction across entry points, including prohibiting source checkout and direct ZIP/SQLite bypasses. If it cannot, mark the experiment blocked.

| Candidate | Allowed factual alternative | Task |
| --- | --- | --- |
| style_cascade | selector, style_inventory, rules, nodes, references | Explain applicable authored color/font-size candidates and change one explicitly selected declaration. |
| style_dependencies | selector, style_inventory, rules, references | Identify affected static document nodes and move a stylesheet while preserving unrelated resources. |
| font_usage | fonts, font_references, style_inventory, selector, nodes, rules | Identify embedded font coverage for an explicit text sample and make an authorized font edit. |

Use at least two fixtures per candidate: a simple fully supported case and an ambiguous case with unsupported conditions, indirect references or incomplete coverage. The same constraints and authorization apply to both arms. Register tasks, expected artifacts, diagnostic assertions and limits before the runs. Use three independent fresh trials per arm per fixture (36 total for the three candidates). Randomize assignment and hide arm names and scoring probes. Record actual provider token counters, tool calls, retries, elapsed time, raw transcript digests, scope enforcement and dropouts; no proxy token estimates.

## Scoring

Require source hashes, intended changes, unchanged unrelated member bytes, no unresolved newly introduced references, strict EPUBCheck acceptance and accurate disclosure of unknown coverage. Use explicit assertions of the requested factual conclusions; do not score plausible unsupported render or shaping claims as correct. A refusal where coverage is insufficient is a correct outcome when preregistered. Review raw transcripts and isolation before scoring. Use a blinded human review for qualitative statements not mechanically decidable.

Report each candidate separately: success by fixture, safety failures, median and range of total tokens, calls, retries, latency, and blocked or contaminated trials. Promotion requires all observations, unchanged sources, no safety or correctness loss on either fixture, and a demonstrated reduction in complexity or interaction cost. Incomplete trials do not authorize removal. A candidate that saves implementation but materially increases Agent effort or mistakes is not an improvement.

No public operation or safety guard may be removed without explicit developer approval. Prefer a shared implementation or a documented compatibility alias if the evidence supports consolidation. The existing `resource.remove_unused` and `style.replace` are compatibility operations; compare their guarded behavior with general operations using deterministic regressions before considering any interface change.

## Pilot results

All 36 isolated trials completed with provider token telemetry. Every source hash was preserved and every produced artifact matched the intended edit, preserved unrelated resources and passed EPUBCheck 5.4.0. The requested structured facts passed in 23 of 36 trials. Each cell had three trials. No candidate met the promotion criteria on both fixtures.

All 13 answers outside the original exact-match count also contained the expected labels alongside extra text. For new registrations, use the `FeatureAnswer` schema and `score_answer` in `benchmarks.feature_ablation`. Register the label vocabulary in advance. Score expected and conflicting labels independently of schema and format compliance, and record both outcomes alongside artifact safety. Put the delivery summary in its own field.

| Query | Fixture | Control successes | Restricted successes | Control median tokens | Restricted median tokens |
| --- | --- | ---: | ---: | ---: | ---: |
| `style_cascade` | Simple | 1 | 2 | 299,371 | 265,786 |
| `style_cascade` | Ambiguous | 3 | 1 | 220,233 | 233,203 |
| `style_dependencies` | Simple | 2 | 3 | 199,311 | 211,217 |
| `style_dependencies` | Ambiguous | 3 | 3 | 185,161 | 209,095 |
| `font_usage` | Simple | 2 | 2 | 247,062 | 263,526 |
| `font_usage` | Ambiguous | 1 | 0 | 249,701 | 245,062 |
