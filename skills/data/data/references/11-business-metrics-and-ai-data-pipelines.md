# Business Metrics, Cohort Analytics & Unstructured / RAG Data Engineering

## 1. Business Analytics, Semantic Layer & Cohort Pitfalls

When designing KPIs, dashboards, retention curves, funnels, or executive reports, enforce these 5 invariants:

| Trap | How It Produces Fake Business Numbers | Fix / Invariant |
| :--- | :--- | :--- |
| **Right-Censoring in Cohorts** | Measuring 30-day retention or 14-day conversion including users who signed up 5 days ago artificially collapses the curve | Filter strictly to **matured cohorts** (`signup_date <= CURRENT_DATE - maturity_days`) or compute Kaplan-Meier survival curves |
| **Non-Additive Metric Summation** | Summing daily `DAU` to compute `MAU` (double-counts active users!), or averaging daily rates (`AVG(daily_conv)`) instead of weighting | Store raw numerator & denominator (`SUM(converted) / NULLIF(SUM(eligible), 0)`); compute `COUNT(DISTINCT)` or **HLL sketches** at the target grain |
| **Calendar & Period-Length Distortion** | Comparing Feb (28 days) vs Mar (31 days) creates a phantom `+10.7%` MoM spike; weekday/weekend mixes skew short ranges | Normalize to **daily averages / same-weekday YoY / trailing 28-day rolling windows** (`L28D`) for executive trendlines |
| **Retroactive Refunds & Accounting Freeze** | Chargebacks, late invoices, or medical claim adjustments mutate closed prior months, causing finance and BI to disagree | Separate **Accounting Freeze** (immutable closed-month ledger + adjustment entries in current month) from **Live Attribution** (restated event-date cohorts) |
| **Metric Sprawl** | Three dashboards define `Active User`, `MRR`, or `Churn` differently and leadership loses trust | Publish **one canonical Gold / Semantic Layer definition** locking numerator, denominator, timezone, and exclusion filters (bots, internal tests, cancelled trials) |

- **Funnel Attribution Hygiene:** Pin whether a funnel is **strictly ordered** (`A -> B -> C` within a bounded conversion window) vs unordered, and specify the counting unit (**unique users** vs **sessions** vs **orders**).

```sql
-- Matured 30-Day Cohort Retention (eliminates right-censoring & unweighted rate bias!)
WITH cohorts AS (
    SELECT user_id, DATE_TRUNC('week', signup_at_utc) AS cohort_week, signup_at_utc
    FROM silver.dim_users
    -- CRITICAL: exclude immature signups that have NOT had 30 days to retain yet
    WHERE signup_at_utc <= TIMESTAMP :as_of_utc - INTERVAL '30 days'
),
retained AS (
    SELECT DISTINCT c.user_id
    FROM cohorts AS c
    JOIN silver.fct_user_activity AS a
      ON a.user_id = c.user_id
     AND a.event_at_utc >= c.signup_at_utc + INTERVAL '23 days'
     AND a.event_at_utc <  c.signup_at_utc + INTERVAL '30 days'
)
SELECT
    c.cohort_week,
    COUNT(c.user_id) AS matured_users,
    COUNT(r.user_id) AS retained_w4_users,
    -- Store raw numerator/denominator; compute weighted ratio at presentation grain
    ROUND(100.0 * COUNT(r.user_id) / NULLIF(COUNT(c.user_id), 0), 2) AS w4_retention_pct
FROM cohorts AS c
LEFT JOIN retained AS r ON c.user_id = r.user_id
GROUP BY 1
ORDER BY 1;
```

## 2. Unstructured, Multimodal & RAG Data Engineering Pipelines

RAG and document-AI failures are usually **data engineering bugs**, not prompt bugs. Treat unstructured ingestion with the same rigor as tabular ETL:

### Document Parsing, Cleaning & Chunking Physics
- **Preserve Structure & Tables:** Naive fixed-token chunking slices tables, headers, footnotes, and numeric rows in half, destroying factual accuracy. Use **layout-aware parsers** (extracting Markdown/HTML tables intact with column headers repeated) and prepend **hierarchical parent context** (`document_title > section_heading > subsection`) to every chunk.
- **Deduplicate BEFORE Embedding:** Crawl mirrors, email threads, and document revisions create 5–20× near-duplicate chunks that waste embedding spend AND fill all `top_k` slots with copies of one paragraph! Run exact `SHA256` content hashing + **MinHash/LSH** near-deduplication in Silver before calling any embedding API.
- **Metadata & Access-Control Propagation:** Carry `source_uri`, `doc_id`, `updated_at_utc`, `tenant_id`, and `acl_groups` onto every chunk at ingestion time so retrieval enforces **pre-filtered tenant/ACL isolation** (`references/02-storage-nosql-vector-and-temporal.md`).

### Embedding Versioning, Indexing & Hybrid Retrieval
- **Embedding Model Version Lock-In:** Vector spaces from different models (or dimensions) are mathematically incompatible — **never mix two embedding models in the same index**. Store `(chunk_id, chunk_hash, embedding_model_id, embedding_dim, embedded_at_utc)` so you can incrementally re-embed only changed chunks and run blue/green index swaps when upgrading models.
- **Hybrid Retrieval (Lexical + Dense + Reranker):** Dense embeddings miss exact identifiers — SKUs, error codes (`ORA-01555`), course/medical codes (`TA059`, `ICD-10 J18.9`), and rare proper nouns. Pair **BM25 / full-text search + dense vector search (Reciprocal Rank Fusion — RRF)** followed by a lightweight **cross-encoder reranker** on the top `30–50` candidates before passing top `5–10` to the LLM.
- **Stale & Deleted Document Hygiene:** Implement **tombstone/delete propagation** from source CMS/Drive/DB so deleted or revoked files disappear immediately from the vector index (stale chunks leak revoked permissions and outdated policies!).
- **Diagnose Retrieval Before Generation:** Maintain a small curated golden eval set (`query -> expected_chunk_ids`) and track **Recall@K & MRR** separately from LLM answer faithfulness so you know whether errors come from ingestion/chunking, retrieval, or generation.

```sql
-- Silver RAG Chunk Contract + Reciprocal Rank Fusion (RRF, k = 60) Hybrid Retrieval
WITH lexical AS (
    SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY bm25_score DESC) AS r_lex
    FROM rag.chunks
    WHERE tenant_id = :tenant_id AND is_deleted = FALSE AND text_search @@ plainto_tsquery(:q)
    LIMIT 50
),
dense AS (
    SELECT chunk_id, ROW_NUMBER() OVER (ORDER BY embedding <=> :q_vec ASC) AS r_vec
    FROM rag.chunks
    WHERE tenant_id = :tenant_id AND is_deleted = FALSE
    LIMIT 50
)
SELECT
    COALESCE(l.chunk_id, d.chunk_id) AS chunk_id,
    COALESCE(1.0 / (60 + l.r_lex), 0.0) + COALESCE(1.0 / (60 + d.r_vec), 0.0) AS rrf_score
FROM lexical AS l
FULL OUTER JOIN dense AS d ON l.chunk_id = d.chunk_id
ORDER BY rrf_score DESC
LIMIT 30; -- Pass top 30 to cross-encoder reranker -> top 5-10 to LLM
```
