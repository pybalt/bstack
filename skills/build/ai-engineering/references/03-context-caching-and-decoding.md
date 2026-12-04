# 03 — Context Engineering, KV-Caching & Constrained Decoding

## 1. Context Rot & Lost-in-the-Middle Physics

Advertised maximum context windows (`128k–2M` tokens) do **not** equal effective usable reasoning windows. Treat every extra token as an attention tax that degrades accuracy, latency, and spend.

### Empirical Degradation Curves

- **Context Rot (`10k -> 100k+` tokens):** Under semantic retrieval with plausible distractors (unlike trivial lexical needle-in-a-haystack), accuracy drops **`20%–50%`** as context grows from `10k` to `100k+` tokens. On **LongMemEval**, frontier models suffer steep degradation moving from `~300`-token focused history to `~113k`-token full history. Repeated-pattern replication also degrades via autoregressive drift. Under heavy distractors, models fail asymmetrically: some over-abstain while others confidently hallucinate.
- **Lost-in-the-Middle U-Curve:** Models `>= 13B` exhibit a strong U-shaped attention curve: accuracy drops **`> 20%`** when critical facts sit in the middle of retrieved documents, falling **below closed-book accuracy** at `20–30` documents.
- **Document Saturation Ceiling:** Reader performance saturates past **`20` retrieved documents** (adding documents beyond `20` yields only `~1%–1.5%` marginal gain while multiplying distractors and cost).
- **Decoder-Only Query Visibility:** Decoder-only causal attention cannot attend backward from context tokens to a query placed at the very end. Place high-level task intent at the prefix **and** repeat the immediate objective/question at the tail to exploit both primacy and recency bias.

### Context Placement Rules

1. **Prefix (Primacy Zone):** Frozen tool schemas, immutable system policy, pinned `DO_NOT` constraints, and top-ranked evidence.
2. **Middle (Low-Recall Zone):** Supporting reference snippets and historical turns — **never** bury critical prohibitions or primary facts solely in the middle.
3. **Tail (Recency Zone):** Dynamic per-request variables (timestamps, user state), active `todo.md` plan recitation, and the immediate user query.
4. **Judge Context-Rot Prevention:** Never blindly feed an entire raw multi-turn agent trace into every LLM judge. Supply only the scoped evidence slice needed for that binary rubric, or equip long-trace judges with a targeted trace-search tool so traces neither rot nor overflow the judge's window.

---

## 2. Compaction Governance Decay & Long-Horizon Hygiene

### The `~17%` Constraint Retention Trap

Naive LLM prose summarization prioritizes "what progressed" over negative constraints, retaining only **`~17%`** of session `DO_NOT` rules across compaction passes. After `2–3` compactions, the agent suffers governance amnesia:
- Violates explicit user or policy prohibitions (`DO_NOT delete`, `DO_NOT email external domains`).
- Retries previously failed approaches in an infinite loop, re-sending `100k+`-token payloads until hitting **Denial-of-Wallet**.
- Opens a **subtraction attack** surface where untrusted input forces repeated compactions to evict earlier rules (see `security` for adversarial prompt-injection containment).

### Constraint-Preserving Long-Horizon Protocol

1. **Pin `DO_NOT` Constraints Outside Compaction:** Run a deterministic or dedicated constraint extractor to store active prohibitions in an **immutable pinned block** injected inside the static header — never trust prose summaries to preserve prohibitions.
2. **Recite Objectives at the Tail (`todo.md`):** Rewrite the active checklist / current step goal into the tail of the message list so recency bias prevents long-horizon goal drift.
3. **Clear Stale Tool Outputs — Keep Error Tracebacks:** Evict verbose raw payloads once consumed (replace with compact file path or summary pointer), **but NEVER sanitize away failed tool calls or error tracebacks**. Preserving concise error traces forces the model to update priors instead of repeating the exact broken invocation.
4. **Isolate Noisy Exploration in Sub-Agents:** Offload broad codebase/document search into stateless sub-agents that return compact structured summaries instead of polluting the main session window.
5. **Externalize State to Filesystem / Store:** Persist scratchpads, intermediate tables, and plans to disk/KV storage referenced by handle rather than carrying full artifacts in every prompt turn.

---

## 3. KV-Cache Prefix Stability & Economics

**KV-cache hit rate is FinOps metric #1** for multi-turn apps and agents. Prefix cache reads deliver a **`90%–95%` input token discount** (`~10x` cost cut) and slash prefill TTFT, breaking even by **Request #2** (standard TTL) or **Request #3** (1h TTL).

### Mandatory Byte-for-Byte Prefix Layout

Prefix caching hashes exact token sequences from **byte 0**. A single mutated byte early in the prompt invalidates the entire downstream cache.

```text
[1. tools]        Sorted, frozen JSON schemas + cache breakpoint
                  -> NEVER add, remove, or reorder tools mid-session
[2. system]       Static instructions, immutable policy, curated few-shot + cache breakpoint
                  -> ZERO timestamps, request UUIDs, trace IDs, or per-user counters here
[3. static_docs]  Shared KB / pinned DO_NOT constraint block + cache breakpoint
                  -> Stable across turns within the session/tenant
[4. messages]     Strictly append-only conversation history
                  -> Place ALL dynamic state (current_time, user_state, todo.md) at the TAIL
```

### Mask, Never Mutate Tools Mid-Session

- **Trap (`ai/prefix-cache-bust`):** Dynamically stripping or appending tools in the `tools` array as the agent changes workflow phase busts KV-cache from token 0 on every turn.
- **Fix:** Keep the active `tools` schema array frozen for the session (within the `<= 20–30` cap) and restrict phase-disallowed tools via **state-machine logit masking** or deterministic out-of-band refusal messages.

### Provider Prompt-Caching API Matrix

| Caching Mechanism | Trigger / Control | Minimum Prefix | Standard Write | Extended Write | Read Hit Cost | Breakeven |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Explicit Breakpoint (Anthropic)** | Explicit `cache_control` markers (max **4 breakpoints**) | `1024–4096` tok (model-dependent) | **`1.25x`** (5m TTL) | **`2.0x`** (1h TTL) | **`0.1x`** (`90%` off; down to `0.025–0.05x` select tiers) | Req #2 (5m) / Req #3 (1h) |
| **Implicit Prefix (OpenAI)** | Automatic longest-prefix match + Responses API TTL | **`1024` tokens** | **`1.25x`** on GPT-5.6+/6 tiers (`1.0x` zero write premium on earlier GPT-4.1/5 tiers; ~30m TTL / implicit) | **`2.5x`** (12h–24h TTL) | **`0.1x`** (`90%–95%` off) | Req #2 |

---

## 4. Constrained Decoding & Structured Output Physics

### The Reasoning Collapse Penalty

Enforcing strict JSON/CFG grammar constraints directly during multi-step reasoning induces cognitive crowding even when syntax parse errors hit `0%`:
- Empirical **GSM8K** benchmark drop: Free-form reasoning **`75.1%`** -> JSON-instructed **`64.7%` (`-10.4 pp`)** -> Schema-constrained JSON **`48.9%` (`-26.2 pp`)**.
- **Task-Dependent Split:** Strict JSON-mode **helps or preserves** pure classification and flat extraction tasks, but **degrades** math, multi-step logic, planning, and complex code reasoning.

### Mandatory Structured-Output Recipes

1. **NL-to-Format 2-Step Decoupling (Default for Reasoning):**
   - **Step 1 (Reasoning Pass):** Allow the model to reason and derive the answer in unconstrained natural language (or concise bullet points).
   - **Step 2 (Extraction Pass):** Pass the Step-1 output to a fast, cheap model with strict CFG/JSON Structured Outputs (`100%` schema guarantee) purely to format fields.
2. **Mandatory Key-Order Invariant (Single-Pass Structured JSON):**
   - Whenever a single JSON object contains reasoning and a final conclusion, **ALWAYS declare `reason` / `evidence` BEFORE `answer` / `verdict`**:
     ```json
     {
       "evidence_quote": "exact snippet from source or trace",
       "reason": "step-by-step verification against rubric",
       "verdict": "PASS"
     }
     ```
   - Placing `answer` before `reason` collapses accuracy (e.g., on Last Letter reasoning) because autoregressive decoding commits to the answer token before generating the reasoning tokens.
   - Keep structured schemas flat and minimal (`2–3` top-level keys where possible).
3. **Concision, Grounding & Prompt Versioning:**
   - Instruct for concise outputs whenever verbosity is unneeded — shorter responses reduce both hallucination surface area and decode latency/cost.
   - Require explicit source/span grounding for factual claims.
   - Pin prompt versions alongside model snapshot IDs in VCS; treat model snapshot upgrades as breaking changes requiring regression-suite re-execution.
