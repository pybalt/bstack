---
name: ai-engineering
description: "Use when architecting, evaluating, optimizing, or auditing LLM applications and AI agents: deciding deterministic code vs workflows vs bounded agents, model cascading and prefill/decode latency SLOs, bottom-up error analysis and calibrated binary LLM-as-a-Judge evals (Cohen's kappa, Rogan-Gladen, pass^k), fixing context rot, compaction governance decay, KV-cache prefix busts, and constrained-decoding reasoning drops, designing ACI/MCP tool schemas under the 20-30 tool cap, enforcing out-of-band agent runtime bounds and MAST multi-agent reliability, tuning hybrid retrieval and chunking for LLM consumption, or instrumenting OTel GenAI spans and cost-per-verified-success FinOps. Skip for prompt-injection threat modeling and OWASP ASI01-10 defense (use security), upstream ETL/PDF/vector-DB indexing pipelines (use data), or K8s/CI rollout runbooks (use ship-ops)."
version: 1.0.0
author: Leonel Baltazar Bravo
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [ai-engineering, llm, agents, evals, llm-as-a-judge, context-engineering, prompt-caching, mcp, aci, rag, mast, opentelemetry, finops]
    related_skills: [security, data, backend, ship-ops, evolve, qa-verify]
---

# AI Engineering (LLM Systems, Evals & Bounded Agents)

Eliminate **silent production failures** in LLM apps and agents — uncalibrated judges, `pass^k` collapse, context rot, compaction governance decay, KV-cache busts, constrained-decoding reasoning drops, MCP tool overload, and runaway agent loops.

## When to Use — and When NOT to Use

- **Use when:** selecting deterministic code vs workflows vs bounded agents; tuning model cascades or TTFT/TPOT goodput; running error analysis and calibrating binary evals (`pass^k`, Cohen's kappa, Rogan-Gladen); preventing context rot, KV-cache busts, or constrained-JSON reasoning drops; designing ACI/MCP tools; hardening bounded agent loops and MAST reliability; tuning LLM-side hybrid retrieval/chunking; or instrumenting OTel GenAI spans and `cost_per_verified_success`.
- **Do NOT use for:** prompt-injection/CaMeL threat modeling, OWASP LLM/Agentic `ASI01`–`ASI10`, or MCP SHA-256 rug-pull defense (use `security`); upstream PDF/ETL ingestion, dedup, or vector DB indexing physics (use `data`); general CRUD/API/DB backend design (use `backend`); CI/K8s rollouts and PagerDuty alerting (use `ship-ops`); evolutionary multi-variant prompt search (use `evolve`); or E2E software release verification (use `qa-verify`).

## 1. Mode Router (Strict Progressive Disclosure)

Load **ONLY the 1–2 `references/*.md` files** matching the active job — never read the full tree upfront.

| User intent / active job | Load ONLY these file(s) | Scripts / assets |
| :--- | :--- | :--- |
| **Gate 0, workflow vs agent, Adaptation Ladder, model cascades, TTFT/TPOT physics** | `references/01-architecture-and-adaptation-ladder.md` | — |
| **Error analysis, binary evals, judge calibration (kappa/Rogan-Gladen), `pass^k`** | `references/02-eval-science-and-error-analysis.md` | `scripts/eval_scorecard.py`, `assets/eval-rubric-template.md` |
| **Context rot, compaction amnesia, KV-cache prefix layout, constrained JSON drop** | `references/03-context-caching-and-decoding.md` | — |
| **ACI tool contracts, `<=20–30` MCP tool cap, pagination, poka-yoke errors** | `references/04-tools-aci-and-mcp-design.md` | — |
| **Bounded agent runtime, circuit breakers, dual-control drop, MAST 14-mode audit** | `references/05-bounded-agents-and-multi-agent-reliability.md` | — |
| **Hybrid BM25+dense retrieval, chunking geometry, OTel GenAI spans, LLM FinOps** | `references/06-rag-retrieval-and-observability-finops.md` | — |
| **Audit or diagnose production LLM/agent failure modes (`ai/*` 20-trap catalog)** | `references/07-failure-catalog.md` | `scripts/eval_scorecard.py` |

**Deterministic Script (Python 3 stdlib, JSON stdout, exit `0` pass / `1` gate fail / `2` error):**
- `python3 scripts/eval_scorecard.py --runs runs.jsonl [--baseline base.jsonl] [--judge-cal cal.jsonl] [--k 5] [--min-pass-pow-k 0.70] [--allow-partial-k] [--min-kappa 0.70] [--min-tpr 0.85] [--min-tnr 0.85] [--max-slice-drop 0.05] [--max-cost-ratio 1.25]` — Wilson 95% CI, unbiased `pass@k`/`pass^k`, Cohen's kappa, TPR/TNR, Rogan-Gladen + joint bootstrap 95% CI, slice regressions, cache hit rate, and cost-per-success deltas.

## 2. Task & Invariant Lock

Before writing prompts, evaluators, tools, or agent loops, **state 2 lines out loud**:
1. **Active Mode & Workload Shape** (e.g., *Eval Calibration — 120 traces, binary policy judge* · *Bounded Agent — 14 tools, interactive TTFT <500ms*).
2. **Primary Invariant to Protect** (e.g., *Gate 0 deterministic first* · *`pass^5 >= 0.75` on outcome state* · *Prefix byte-frozen `tools -> system -> static_docs`*).

## 3. Universal Non-Negotiable Operating Laws

1. **Pass Gate 0 before calling an LLM.** If deterministic code, SQL, regex, or rules solve `>=95%`, ship deterministic code. Climb the Adaptation Ladder (prompting -> retrieval/context -> fixed workflow -> bounded agent -> fine-tuning) only on measured eval ceilings.
2. **Error analysis precedes evaluators.** Spend `60–80%` of eval effort reading traces: human open-coding of `>=30` traces (`~100` to saturation) before LLM-assisted axial clustering. Build one strict binary `{PASS, FAIL}` grader per failure mode; ban 1–5 Likert scales.
3. **Never trust an uncalibrated judge.** Calibrate cross-family judges on `100–200` domain-expert labels (train/dev/test) to `kappa >= 0.70` and `TPR/TNR >= 0.85`, apply Rogan-Gladen bias correction with joint bootstrap 95% CI, and enforce A/B swap invariance.
4. **Grade ground-truth Outcomes AND Transcripts on `pass^k`.** Polite text yields `>57%` false accepts when environment state fails; assert DB/file/API state (`r_action * r_output`) and gate unattended agents on unbiased `pass^k` (`k >= 5`), never `pass@k`.
5. **Decouple reasoning from rigid decoding.** Strict constrained JSON drops reasoning `-10.4` to `-26.2 pp`; reason in natural language first (NL-to-Format) or emit `reason` before `answer`.
6. **Protect KV-cache prefix stability and active tool budget.** Freeze `tools -> system -> static_docs` byte-for-byte, move dynamic state and `todo.md` to tail, cap active tools `<=20–30`, pin `DO_NOT` rules outside compaction, and retain concise error tracebacks.
7. **Enforce bounds and governance out-of-band.** Cap `max_steps` (`<=30`), `max_tokens`, `max_usd`, wall clock, repetitive tool-call hashes, and mutating tool permissions in deterministic proxy/runtime code — never solely in prompts.

## 4. Verification & Completion Gate (Anti-Rationalization)

- [ ] **Mechanical Gate:** `scripts/eval_scorecard.py` executed against current runs (plus `--baseline` and `--judge-cal` where applicable) with `verdict: "PASS"` and zero unresolved slice regressions or cost/cache spikes.
- [ ] **Scope Honesty:** Explicitly separate **Verified** (state assertions / calibrated holdout), **Sampled** (targeted + random prod traces), and **Unchecked** failure surface; never ship a model swap without error-analysis proof.
- [ ] **Boundary Discipline:** Confirm security threat modeling (`security`), upstream RAG ETL/indexing (`data`), and rollout SLO runbooks (`ship-ops`) are cleanly cross-linked rather than improvised inline.
