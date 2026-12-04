# 01 — Architecture, Adaptation Ladder & Inference Physics

## 1. Gate 0 & The Workflow-to-Agent Ladder

Never introduce probabilistic inference where deterministic logic solves the problem cleanly. Start at Step 0 and advance **one rung at a time** only when measured error analysis proves the current rung hits a hard ceiling.

```text
Step 0 [Gate 0] : Can regex, SQL, deterministic rules, or classical ML solve >=95%?
                  -> YES: Ship deterministic code. Do NOT call an LLM.
Step 1          : Does a single Augmented LLM (prompt + retrieval + schema check) meet target?
                  -> YES: Ship one call with strict L1 verification.
Step 2          : Is the control flow known ahead of time?
                  -> YES: Pick the simplest fixed workflow pattern below.
Step 3          : Does a domain-bounded multi-step SOP with explicit handoffs cover all branches?
                  -> YES: Ship bounded routines with deterministic state transitions.
Step 4          : Are step count and branching genuinely unpredictable AND environment feedback verifiable?
                  -> ONLY NOW build a bounded agent loop (load 05-bounded-agents-and-multi-agent-reliability.md).
```

### Fixed Workflow Selection Matrix

Use raw provider SDKs and plain control flow (`sequential`, `parallel`, `if`, `for`). Heavy orchestration frameworks obscure prompt state, break KV-cache prefixes, inflate latency, and hide silent state bugs.

| Pattern | Control Flow | Use When | Mandatory Guardrail |
| :--- | :--- | :--- | :--- |
| **Prompt Chaining** | Linear `Step A -> Gate -> Step B` | Multi-stage transformations where accuracy jumps when decomposing subtasks | Insert deterministic programmatic assertions (schema, bounds, non-empty) between every link |
| **Routing** | Lightweight classifier -> specialist branch | Heterogeneous intents requiring distinct prompts, tools, or model tiers | Measure OOD fallback rate; route uncertain items to the strong specialist |
| **Parallelization (Sectioning)** | Fan-out independent subtasks -> deterministic merge | Expansive-output jobs or independent checks (e.g., separate rubric judges) | Bound concurrency to stay inside RPM/TPM limits; isolate per-branch errors |
| **Parallelization (Voting)** | `N` independent samples -> majority / consensus gate | High-stakes binary classification or moderation where variance dominates | Require explicit tie-breaking / human escalation; cap `N` against latency/cost SLO |
| **Orchestrator-Workers** | Planner emits dynamic task list -> stateless parallel workers -> synthesizer | Subtask count/structure depends on input (e.g., multi-file code or document audit) | Cap max worker count and fan-out budget out-of-band |
| **Evaluator-Optimizer** | Generator -> Rubric Evaluator -> feedback retry loop | Clear objective criteria where iterative revision measurably lifts pass rate | Hard `max_iterations` (`<=3`) + stop if score fails to improve monotonically |

### Natural-Language Planning vs Cheap-Model Translation

- **Plan in natural language:** Planning steps expressed in natural language remain resilient when downstream tool schemas or API signatures change.
- **Translate with smaller models:** Converting a verified natural-language plan into executable structured commands is significantly simpler than planning itself; delegate command translation to a faster, cheaper model gated by deterministic schema validation.

---

## 2. The Adaptation Ladder (When to Fine-Tune — and When NOT To)

Climb strictly in order; never pay training and data-maintenance overhead before exhausting upstream rungs.

| Rung | Mechanism | Solves | Failure Ceiling Signal to Advance |
| :--- | :--- | :--- | :--- |
| **1. Prompt Engineering** | Clear instructions, role boundaries, concise output targets, curated few-shot examples | Task ambiguity, edge-case formatting, basic policy rules | Error analysis proves persistent failures despite clean prompt & examples |
| **2. Context & Retrieval** | Hybrid BM25 + dense retrieval, selective evidence ordering, verified tool outputs | Missing private/fresh facts, stale knowledge, domain lookup errors | Context is already accurate and compact, yet style/domain behavior still misses |
| **3. Structured Workflows** | Decomposition into chaining, routing, parallel sectioning, or evaluator-optimizer | Multi-step cognitive overload, mixed-task interference | Single-call latency/cost too high or strict domain shorthand cannot fit in prompt |
| **4. Bounded Agent Loop** | Dynamic tool invocation with verifiable environment assertions and hard caps | Unpredictable multi-step exploration with deterministic state feedback | Task solved accurately but unit cost or latency violates SLO |
| **5. Fine-Tuning (Last Resort)** | Parameter-efficient adapters (LoRA/QLoRA) or distilled small models on curated trajectories | Strict style/format/domain-jargon internalization; distilling a proven strong pipeline into a fast small model | Never fine-tune to inject volatile facts (use retrieval) or to fix an unmeasured prompt bug |

**Fine-Tuning Operational Laws:**
- Fine-tuning shifts the bottleneck from prompt engineering to **dataset curation, leakage control, and ongoing drift maintenance**.
- Always start from off-the-shelf checkpoints that already partially satisfy the task rather than training from scratch, and gate every adapter update against a clean holdout regression suite to catch drift or catastrophic forgetting.

---

## 3. Model Selection, Switching Discipline & Cascading

### Never Switch Models Without Error-Analysis Proof

- **Trap:** Swapping foundation models on intuition ("maybe Model B is smarter") wastes engineering cycles and hides retrieval, context-rot, or rubric bugs.
- **Rule:** Conduct trace error analysis first. Only switch or onboard a new model provider when failure buckets prove model capability or alignment is the bottleneck.
- **Migration cost:** Onboarding a new provider or absorbing a snapshot bump requires re-auditing prompts and re-calibrating LLM judges because proprietary prompt sensitivities shift across model releases.

### Model Cascades & Preference Routing

Routing traffic between cheap and frontier tiers delivers major unit-economics gains **only when gated by a high-specificity verifier**:

- **Confidence-Gated Cascades:** Invoke a fast/cheap tier first, verify output via deterministic assertions or a calibrated high-TNR confidence checker, and escalate failures to the frontier tier. Well-calibrated cascades achieve up to `85%–98%` cost reduction at frontier parity (or `+4%` accuracy at equal spend).
- **Preference-Trained Routers:** Train a lightweight query classifier on historical pass/fail preference logs to route `2x–85%+` cheaper while retaining `~95%` frontier quality.
- **Router OOD Cliff (RouterBench reality):** Static routers degrade toward random selection under out-of-distribution domain shift, causing **silent recall drops** where cheap models emit fluent wrong answers.
- **Mandatory Cascade Recipe:**
  1. Run deterministic L1 gates (JSON validity, schema enums, regex/DB ID existence, citation span check) on every cheap-tier response.
  2. Escalate immediately to the frontier tier on *any* L1 failure, low verifier confidence, or high-impact slice (`billing`, `legal`, `destructive_action`).
  3. Continuously audit a random `2%–5%` sample of non-escalated cheap-tier outputs with a calibrated judge to detect silent OOD recall decay.

---

## 4. Inference Workload Physics & Latency/Goodput SLOs

### Prefill vs Decode Asymmetry

LLM inference consists of two distinct physical regimes with opposing hardware bottlenecks:

| Phase | Computation Profile | Hardware Bottleneck | Latency Metric Governed | Primary Optimization Levers |
| :--- | :--- | :--- | :--- | :--- |
| **Prefill** (prompt ingestion) | Parallel matrix multiplications across all input tokens | **Compute-bound** | **TTFT** (Time to First Token) | Prefix KV-caching, prompt compression, Chunked Prefill, shorter contexts |
| **Decode** (token generation) | Sequential autoregressive generation (1 token/step) | **Memory-bandwidth-bound** (reads weights + KV-cache from HBM every token) | **TPOT** (Time Per Output Token) / **ITL** (Inter-Token Latency) | Shorter outputs, PagedAttention, quantization, speculative decoding, smaller distilled models |

Exact end-to-end latency identity:

$$\text{Total\_Latency} = \text{TTFT} + (\text{TPOT} \times N_{\text{output\_tokens}})$$

Long contexts amplify KV-cache memory footprint linearly with `seq_len * batch_size`, making long-context serving acutely memory-bandwidth-bound.

### Serving & Goodput Invariants

- **Decouple Prefill and Decode pools** in self-hosted production clusters so compute-heavy long-prompt prefills do not stall memory-bound decode batches (or enable **Chunked Prefill** + **PagedAttention** to eliminate VRAM fragmentation).
- **Throughput vs Latency Trade-off:** Aggressive dynamic batching can **double or triple** raw throughput, but directly degrades TTFT and TPOT. Measure **Goodput** — requests per second (or minute) simultaneously satisfying **both** TTFT and TPOT SLOs (e.g., `TTFT <= 200ms` and `TPOT <= 100ms`), never raw tokens/sec alone.

### Product Readiness & Latency Budgets

- **Anchor latency to user context:** Interactive chat/coding demands streaming with `TTFT < 500–800ms` (strict real-time `< 200ms`) and `ITL 25–50ms` (`20–40 tok/s`, matching human reading speed). If the baseline human workflow takes 1 hour, an asynchronous 15-second pipeline is already transformative — use provider **Batch APIs** (`50%` cost discount) instead of paying online latency premiums.
- **Track rate-limit headroom:** Monitor live **RPM** (requests/min) and **TPM** (tokens/min; target `> 1M TPM` tier for high-concurrency prod services) to prevent cascading 429 retry storms.
- **Define the usefulness threshold before launch:** Tie technical eval metrics directly to business north-star metrics before shipping (e.g., proving `>= 80%` factual consistency enables safely automating `30%` of support tickets at acceptable escalation cost).
