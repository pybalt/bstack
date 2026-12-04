# 07 — Empirical AI Engineering Failure Catalog (`ai/*` — 20 Traps)

Use this catalog during architecture reviews, PR audits, and incident postmortems. Every trap maps a concrete production symptom to its root cause, deterministic fix, and verification gate.

## Quick Symptom-to-Trap Triage

| Observed Production Symptom | Inspect These Trap IDs First |
| :--- | :--- |
| Token bill spiked `3x–10x` or TTFT jumped without traffic growth | `ai/prefix-cache-bust`, `ai/infinite-retry-dow`, `ai/mcp-tool-bloat`, `ai/unbounded-tool-payload` |
| Agent violates explicit `DO_NOT` rules mid-session or loops endlessly | `ai/compaction-governance-decay`, `ai/prompt-only-governance`, `ai/blind-error-sanitization`, `ai/infinite-retry-dow` |
| CI evals are green, yet users report broken actions or silent misses | `ai/satisfaction-not-success`, `ai/uncalibrated-judge`, `ai/eval-goodhart-saturation`, `ai/pass-hat-k-collapse`, `ai/silent-cascade-recall-drop` |
| Accuracy drops after adding strict JSON output or more context/tools | `ai/constrained-reasoning-drop`, `ai/context-rot`, `ai/mcp-tool-bloat`, `ai/raw-api-tool-wrapper` |
| Multi-agent swarm stalls, deadlocks, or drops handoff facts | `ai/premature-multi-agent`, `ai/compaction-governance-decay` |
| Judge scores drift, invert rankings, or reward bloated text | `ai/uncalibrated-judge`, `ai/likert-drift`, `ai/judge-position-verbosity-bias`, `ai/self-preference-judge`, `ai/vibes-without-error-analysis` |

---

## Complete 20-Trap Catalog

### 1. `ai/context-rot`
- **Symptom:** Dumping `50k–150k` tokens of raw logs, chat history, or retrieved docs into context assuming uniform attention across the full advertised window.
- **Root Cause:** Effective usable context is far smaller than maximum window size; semantic retrieval with distractors loses **`20%–50%`** accuracy from `10k -> 100k+` tokens, and middle-positioned facts suffer a **`> 20%`** Lost-in-the-Middle drop (saturating past `20` docs).
- **Deterministic Fix:** Cap retrieved passages at `<= 10–20` reranked docs, filter distractors pre-prompt, place critical instructions/evidence at prefix and tail, and offload exploration to stateless sub-agents.
- **Verification Gate:** Compare slice pass rate at `10k` vs target context length; reject context additions that do not lift verified pass rate (`03-context-caching-and-decoding.md`).

### 2. `ai/prefix-cache-bust`
- **Symptom:** Multi-turn token bills jump up to `10x` and prefill TTFT spikes while prompt length looks unchanged.
- **Root Cause:** Injecting timestamps, request UUIDs, user counters, or dynamically added/removed tool schemas inside the `tools` or `system` prefix invalidates byte-0 prefix hashing on every turn.
- **Deterministic Fix:** Freeze `tools -> system -> static_docs` byte-for-byte; move all dynamic variables and `todo.md` to the append-only message tail; mask disallowed tools via state-machine constraints instead of mutating tool arrays.
- **Verification Gate:** Track `cache_hit_rate` and `cost_per_success_usd` via `scripts/eval_scorecard.py --baseline` (`max_cost_ratio <= 1.25`).

### 3. `ai/constrained-reasoning-drop`
- **Symptom:** Reasoning/math/planning accuracy collapses immediately after enabling strict JSON Schema / CFG structured outputs despite `0%` parse errors.
- **Root Cause:** Grammar-constrained decoding induces cognitive crowding (`-10.4 pp` JSON-instructed to **`-26.2 pp`** schema-constrained on GSM8K), and placing `answer` before `reason` forces premature token commitment.
- **Deterministic Fix:** Apply **NL-to-Format 2-step decoupling** (free-form reasoning first, cheap structured extraction second); if single-pass JSON is mandatory, ALWAYS place `reason` / `evidence` keys BEFORE `answer` / `verdict`.
- **Verification Gate:** A/B benchmark unconstrained vs structured pipeline on domain reasoning slices via `scripts/eval_scorecard.py`.

### 4. `ai/mcp-tool-bloat`
- **Symptom:** Agent picks wrong tools, hallucinates or mismatches parameters, and burns `30k–55k` input tokens before turn 1.
- **Root Cause:** Attaching `5+` MCP servers (`50–100+` active tools) crashes selection accuracy from `90%–96%` (`< 30` tools) to **`< 70%`** (`100+` tools, `13%–15%` multi-step), with `60%–75%` of failures being parameter mismatches.
- **Deterministic Fix:** Cap active tools at **`<= 20–30`** via deferred `ToolSearch` / RAG-MCP, domain-routed sub-agents, or session-boundary LRU loading.
- **Verification Gate:** Assert `len(active_tools) <= 30` in runtime CI and monitor tool-parameter validation error rate (`04-tools-aci-and-mcp-design.md`).

### 5. `ai/compaction-governance-decay`
- **Symptom:** Long-running agent obeys rules for 15 turns, then suddenly violates explicit `DO_NOT` instructions or loops after context compaction.
- **Root Cause:** Naive LLM summarization prioritizes progress over prohibitions, retaining only **`~17%`** of session `DO_NOT` constraints (also exploitable via subtraction attacks forcing repeated compaction).
- **Deterministic Fix:** Extract and pin `DO_NOT` constraints in an immutable header outside compaction, recite active `todo.md` at the tail, and enforce hard rules out-of-band in proxy code.
- **Verification Gate:** Run multi-compaction endurance tests asserting `100%` retention of pinned prohibitions across `>= 3` compaction cycles.

### 6. `ai/infinite-retry-dow`
- **Symptom:** Runaway worker burns hundreds/thousands of USD/hr re-sending `100k+`-token histories while retrying failing or `429` tool calls indefinitely.
- **Root Cause:** Unbounded agent loop lacks hard host-side step, cost, token, timeout, and duplicate-call circuit breakers.
- **Deterministic Fix:** Enforce out-of-band `max_steps` (`<= 30`), `max_usd`, `max_tokens`, wall-clock timeouts, exponential backoff + jitter, and a `sha256(tool_name + canonical_args)` loop breaker tripping at `>= 3` repeats.
- **Verification Gate:** Fault-injection test returning persistent tool errors must halt deterministically with `ABORT_LOOP_BREAKER` or `ABORT_BUDGET` (`05-bounded-agents-and-multi-agent-reliability.md`).

### 7. `ai/pass-hat-k-collapse`
- **Symptom:** Autonomous agent looks solid in single-run demos (`pass@1` or `pass@5` high) yet fails chronically in unattended production batches.
- **Root Cause:** Stochastic multi-turn failure compounds exponentially (`pass^1 < 50%` drops to **`pass^8 < 25%`** in `tau-bench`; `0.9^5 = 59.0%`). `pass@k` measures best-of-`k` luck, not reliability.
- **Deterministic Fix:** Push deterministic steps into code, set agent temp `0.0`, and evaluate `n >= 5` independent trials per task.
- **Verification Gate:** Gate unattended agents strictly on unbiased **`pass^k` (`k >= 5`)** via `scripts/eval_scorecard.py --k 5 --min-pass-pow-k`.

### 8. `ai/uncalibrated-judge`
- **Symptom:** Raw LLM-judge pass rate looks high (`92%`), or raw `% agreement` is `95%`, yet real defects flood production and model comparisons flip rankings.
- **Root Cause:** Raw `% agreement` hides `TNR = 0` under class imbalance, and uncalibrated judge error biases observed pass rates away from true pass rates.
- **Deterministic Fix:** Calibrate every judge on `100–200` domain-expert labels (train/dev/test), enforce `kappa >= 0.70` and `TPR/TNR >= 0.85`, and apply **Rogan-Gladen** correction with seeded joint bootstrap 95% CI.
- **Verification Gate:** Block CI via `scripts/eval_scorecard.py --judge-cal` (exit `1` on uncalibrated judge, exit `2` on `J <= 0`).

### 9. `ai/likert-drift`
- **Symptom:** Reviewers and judges argue endlessly over `3` vs `4`, scores cluster around `3.5/5`, and aggregate averages hide concrete regressions.
- **Root Cause:** Multi-point Likert scales (`1–5` / `1–10`) in monolithic prompts invite subjective drift and ambiguous trade-offs across criteria.
- **Deterministic Fix:** Replace Likert scales with strict **binary `{PASS, FAIL}`** rubrics — one dedicated evaluator per orthogonal failure mode (track gradual gains via binary sub-checks).
- **Verification Gate:** Audit all rubric templates against `assets/eval-rubric-template.md`; reject any non-binary judge prompt.

### 10. `ai/judge-position-verbosity-bias`
- **Symptom:** Pairwise judge consistently picks Slot A regardless of quality, or awards higher scores to bloated Markdown walls over concise accurate answers.
- **Root Cause:** LLM judges exhibit systematic slot-order preference and length bias when rubrics omit concision constraints.
- **Deterministic Fix:** Run pairwise comparisons in both `(A, B)` and `(B, A)` orders (mark flips as `TIE` / abstain) and explicitly penalize unsupported verbosity in binary rubrics.
- **Verification Gate:** Verify swap-consistency rate and zero correlation between token length and pass probability on held-out calibration traces.

### 11. `ai/self-preference-judge`
- **Symptom:** Candidate prompt or model from Family X scores artificially higher than Family Y when graded by a Family X judge, contradicting human audit.
- **Root Cause:** Perplexity-linked self-enhancement biases models toward outputs generated by their own model family.
- **Deterministic Fix:** Mandate an **independent cross-family judge model** plus deterministic L1 checks wherever objective assertions apply.
- **Verification Gate:** Assert `judge_provider_family != system_provider_family` in eval pipeline config and verify against human gold labels.

### 12. `ai/satisfaction-not-success`
- **Symptom:** Conversational judge or user simulator marks sessions `PASS` because responses sound polite and confident, while actual DB rows, tickets, or files were never updated correctly.
- **Root Cause:** Grading fluency/polish without inspecting environment state yields a **`> 57%` false-accept rate**.
- **Deterministic Fix:** Grade **BOTH Outcome AND Transcript** using composite binary assertions (`r = r_action * r_output`), verifying ground-truth DB/file/API end state directly.
- **Verification Gate:** Every stateful agent eval task MUST define deterministic post-episode state assertions (`02-eval-science-and-error-analysis.md`).

### 13. `ai/eval-goodhart-saturation`
- **Symptom:** Team iterates prompts until CI eval hits `99%`, yet customer complaints increase after release.
- **Root Cause:** Optimizing repeatedly against a static saturated (`>= 95%`) benchmark overfits to frozen judge quirks while new failure modes go untested.
- **Deterministic Fix:** Separate **Capability** evals (retire/graduate at `>= 95%`) from **Regression** evals (`100+` curated CI cases), maintain an untouched rotating holdout, and include random live prod traces in every monitoring batch.
- **Verification Gate:** Track holdout vs dev-set delta; flag divergence `> 5 pp` as Goodhart overfitting.

### 14. `ai/premature-multi-agent`
- **Symptom:** Multi-agent swarm exhibits deadlocks, repeated steps, lost assumptions, or premature sign-off with `41%–86.7%` failure rates.
- **Root Cause:** Distributed implicit state across autonomous peer chats compounds MAST FC1 (`41.8%`), FC2 (`36.9%`), and FC3 (`21.3%`) failures.
- **Deterministic Fix:** Collapse into a single bounded agent or deterministic fixed workflow; if workers are genuinely required, enforce typed shared-state handoffs and multi-level external verification (`+15.6%` gain).
- **Verification Gate:** Benchmark single-agent/workflow baseline against multi-agent candidate on identical `pass^5` and `cost_per_success_usd` gates.

### 15. `ai/blind-error-sanitization`
- **Symptom:** Agent invokes the exact same invalid tool arguments repeatedly across consecutive turns.
- **Root Cause:** Middleware strips failed tool calls and error tracebacks from conversation history to "keep the prompt clean," erasing the negative feedback needed to update priors.
- **Deterministic Fix:** Retain concise structured error tracebacks with actionable poka-yoke recovery hints in message history while evicting only verbose stale success payloads.
- **Verification Gate:** Verify transcript logs retain compact tool-error observations and pair with the `sha256` loop breaker (`03-context-caching-and-decoding.md`).

### 16. `ai/raw-api-tool-wrapper`
- **Symptom:** Simple user goal requires `5–8` fragile tool turns, frequent hallucinated IDs (`~0.46` non-existent ID calls/episode), and high latency.
- **Root Cause:** Exposing internal REST/CRUD endpoints 1:1 forces the LLM to act as an RPC orchestration glue layer.
- **Deterministic Fix:** Consolidate multi-step CRUD flows into high-leverage, strictly namespaced workflow tools with semantic inputs and server-side validation.
- **Verification Gate:** Audit tool registry for chained CRUD sequences; track average tool calls per successful task and invalid-ID rate (`04-tools-aci-and-mcp-design.md`).

### 17. `ai/unbounded-tool-payload`
- **Symptom:** One search/list tool returns an entire DB table or giant JSON dump, instantly exhausting context budget and triggering premature compaction.
- **Root Cause:** Missing pagination defaults, missing `concise` projection, and missing server-side byte/token caps.
- **Deterministic Fix:** Default to `response_format="concise"` and bounded `limit=20–50`, enforce a `<= 25k`-char soft cap, and return `truncated: true`, `next_cursor`, and filter hints.
- **Verification Gate:** Unit-test every list/search tool against oversized fixtures asserting payload size `<= cap` and valid cursor output.

### 18. `ai/silent-cascade-recall-drop`
- **Symptom:** Model router saves `70%` on token spend, but downstream business accuracy quietly erodes on unfamiliar queries.
- **Root Cause:** Preference routers degrade toward random under OOD shift, and unverified cheap models emit fluent wrong answers without escalating.
- **Deterministic Fix:** Gate every cheap-tier output with deterministic L1 assertions or a calibrated high-TNR verifier; escalate failures and high-stakes slices to the frontier tier; audit `2%–5%` random non-escalated traces continuously.
- **Verification Gate:** Run per-slice regression checks in `scripts/eval_scorecard.py --baseline --max-slice-drop 0.05`.

### 19. `ai/vibes-without-error-analysis`
- **Symptom:** Team ships generic "helpfulness" and "hallucination" evaluators before reading real logs; scores look fine while real user failures persist.
- **Root Cause:** Skipping bottom-up trace inspection misses domain-specific failure modes and wastes `60%–80%` of eval leverage.
- **Deterministic Fix:** Manually open-code `>= 30` real traces (`~100` to saturation) with a single internal domain expert ("benevolent dictator"), cluster into axial modes, and build targeted binary evaluators only for persistent failures.
- **Verification Gate:** Require a completed open/axial coding log (`assets/eval-rubric-template.md`) before merging any new LLM judge into CI.

### 20. `ai/prompt-only-governance`
- **Symptom:** Spend limits, read-only boundaries, PII masking, or approval requirements are silently violated in production under long chats or untrusted inputs.
- **Root Cause:** Relying solely on system-prompt prose for governance fails under both compaction decay (`~17%` retention) and indirect prompt injection (`ASI01`/`ASI02`).
- **Deterministic Fix:** Enforce tool ACLs, HITL approval tokens, PII redaction, and `max_steps`/`max_usd` caps deterministically in out-of-band host/proxy code (cross-link **`security`** for full OWASP `ASI01`–`ASI10` hardening).
- **Verification Gate:** Verify every safety/budget policy still holds in an adversarial test where the system prompt is overridden or compacted away.
