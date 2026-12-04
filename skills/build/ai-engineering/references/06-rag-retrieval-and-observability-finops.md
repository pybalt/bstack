# 06 — LLM-Side RAG Retrieval, OTel GenAI Observability & FinOps

> **Ownership Boundary:** This reference covers **LLM-side retrieval consumption, chunking geometry, OTel GenAI spans, LLM FinOps, and optimistic parallel guardrails**. For upstream PDF/layout parsing, SHA256/MinHash deduplication, embedding version lock-in, hybrid SQL/RRF indexing, ACL tombstones, and vector DB physics, load **`data`**. For CI/CD runners, K8s rollout pipelines, and PagerDuty alerting runbooks, load **`ship-ops`**. For ZDR/HIPAA/SOC2 compliance and prompt-injection defenses, load **`security`**.

---

## 1. Retrieval & Chunking Strategy for LLM Applications

### Hybrid Term (BM25) + Dense Embedding Retrieval

- **The Exact-Code Miss Trap:** Converting technical text into dense embeddings obscures rare exact identifiers, error codes, SKUs, and flags (e.g., `EADDRNOTAVAIL (99)`). Pure semantic vector search routinely misses exact-match diagnostics.
- **Complementary Strengths:** Term-based retrieval (BM25 / lexical index) is fast and effective out-of-the-box for exact symbols; dense embeddings capture paraphrases and can be improved iteratively by fine-tuning the embedding model and retriever.
- **Default Production Recipe:** Run **hybrid BM25 + dense retrieval**, fuse candidates, and apply cross-encoder reranking or LLM-powered relevance filtering. When naive vector DB retrieval fails, test bounded **agentic search** (keyword/file/section lookup tools) and measure end-to-end grounded accuracy rather than tuning vector cosine thresholds blindly.

### Task-Driven Chunking Geometry

Choose chunk size from the **output-scaling geometry** of the downstream LLM task, not a one-size-fits-all token count:

| Task Geometry | Definition | Optimal Chunking & Execution Recipe |
| :--- | :--- | :--- |
| **Fixed-Output Tasks** | Output length does **not** grow with input length (e.g., Q&A, single-policy lookup, classification) | Use the **largest coherent chunk** likely to contain the complete answer to minimize retrieval queries and cross-boundary fragmentation |
| **Expansive-Output Tasks** | Output length **grows linearly** with input length (e.g., exhaustive contract audit, multi-entity extraction, full-corpus synthesis) | Use **smaller chunks**, process each chunk independently (parallel sectioning), then **deterministically aggregate / deduplicate** results |

### Reranking & The `<= 20` Retrieved Document Ceiling

- Reader performance **saturates past `20` retrieved documents** (yielding only `~1%–1.5%` marginal accuracy gain while multiplying Context Rot, token spend, and middle-position distractors).
- Cap injected context at **`<= 10–20` reranked passages** (`<= 100–300` tokens per passage for high-precision lookup), filter low-relevance distractors pre-generation, and place top-ranked passages at the **prefix and tail** to counter the Lost-in-the-Middle U-curve (`03-context-caching-and-decoding.md`).
- Require inline source citations/handles for every factual assertion, and instruct the model to abstain explicitly when evidence is absent.

---

## 2. OpenTelemetry (OTel) GenAI Observability

Emit vendor-neutral **OpenTelemetry GenAI semantic conventions (`gen_ai.*`)** instead of locking telemetry into proprietary SDKs.

### Canonical Span Hierarchy

```text
invoke_workflow                         # Root span (gen_ai.conversation.id, app.slice, app.prompt_version)
 └─ invoke_agent                        # Agent loop span (gen_ai.agent.name, agent.step_count, agent.total_usd)
     ├─ retrieval                       # RAG span (retrieval.top_k, retrieval.mode="hybrid", latency_ms)
     ├─ chat <request_model>            # Model call span (provider, model, tokens, cached_tokens, finish_reason)
     └─ execute_tool <svc_action>       # Tool span (gen_ai.tool.name, gen_ai.tool.call.id, tool.status)
```

### Required `gen_ai.*` Attributes & Privacy Invariants

| Span | Mandatory Attributes |
| :--- | :--- |
| **`invoke_workflow`** | `gen_ai.operation.name="invoke_workflow"`, `gen_ai.conversation.id`, `app.slice`, `app.prompt_version` |
| **`invoke_agent`** | `gen_ai.operation.name="invoke_agent"`, `gen_ai.agent.name`, `agent.step_count`, `agent.abort_reason` |
| **`chat`** | `gen_ai.operation.name="chat"`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.response.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`, `gen_ai.response.finish_reasons` |
| **`execute_tool`** | `gen_ai.operation.name="execute_tool"`, `gen_ai.tool.name`, `gen_ai.tool.call.id`, `tool.truncated`, `tool.error_code` |
| **`retrieval`** | `gen_ai.operation.name="retrieval"`, `retrieval.mode`, `retrieval.doc_count`, `retrieval.latency_ms` |

- **Privacy-by-Default Invariant:** Keep `gen_ai.input.messages` and `gen_ai.output.messages` **OFF by default** in production telemetry. Before enabling opt-in content capture for error analysis, strip/mask PII deterministically at ingestion.
- **Bulk Export Readiness:** Select observability backends supporting **true bulk trace export** (Parquet/JSONL/SQL); avoid platforms forcing slow, timeout-prone paginated API loops that block offline error analysis and calibration.

---

## 3. LLM FinOps & Unit-Economics Telemetry

Optimize **outcome-adjusted unit economics**, never raw list price per million tokens. A cheap model that fails `40%` of requests or triggers multi-turn retries frequently costs *more* per verified outcome than a frontier model with high first-pass reliability.

| Metric | Exact Definition | Target / Alert Signal |
| :--- | :--- | :--- |
| **`cost_per_verified_success`** | `sum(cost_usd) / count(verified_successes)` | Primary FinOps KPI; gate CI against `> 1.25x` baseline (`scripts/eval_scorecard.py`) |
| **`cache_hit_rate`** | `sum(cached_input_tokens) / sum(input_tokens)` | High & flat on multi-turn workloads; sudden cliff flags **`ai/prefix-cache-bust`** (`10x` bill spike) |
| **TTFT / TPOT Goodput** | Requests/sec satisfying BOTH TTFT and TPOT SLOs | Interactive chat: `TTFT < 500–800ms`, `ITL 25–50ms` (`20–40 tok/s`) |
| **RPM / TPM Headroom** | Peak requests/min & tokens/min vs provider tier cap | Keep `< 70%` sustained utilization to absorb retry bursts cleanly |
| **Async Batch Ratio** | `%` of non-interactive jobs routed to Batch API | Shift offline extraction/eval jobs to provider **Batch API (`50%` discount)** |

---

## 4. Parallel Optimistic Guardrails with Streaming

Serializing heavy semantic moderation/policy classifiers before starting token generation stacks `300–1000ms` directly onto user TTFT. Split inline checks into two latency tiers:

```text
User Input
 ├─ [Sync <5ms] Deterministic L1 Guardrail (regex, length, PII, schema/ACL check)
 │     └─ On trip -> Block immediately (treat any FP as a production bug; version & log every hit)
 └─ [Pass] -> Launch in PARALLEL:
       ├─ Stream A: Main LLM response stream (buffered by small safety window or chunked SSE)
       └─ Stream B: Semantic / Policy Guardrail Classifier
             ├─ On PASS -> Flush / complete stream with zero extra TTFT
             └─ On TRIP -> Immediately cancel Stream A & emit safe fallback replacement
```

- Keep synchronous deterministic guardrails conservative, version-controlled, and logged — **every user-visible guardrail false positive is a production bug**.
- Run subjective quality judges (faithfulness, completeness, rubric grading) strictly **asynchronously** on logged traces so they never add user-facing latency (`02-eval-science-and-error-analysis.md`).
