---
name: data
description: "Use when making data architecture and database choices (row vs columnar, OLTP vs OLAP vs NoSQL/Vector/Lakehouse, throughput optimization), designing schemas/grains/SCD/data contracts, building idempotent pipelines/DAGs/SQL (dbt, Dataform, DuckDB, Polars, Spark, Airflow, Dagster), solving distributed data/streaming/sketch scale edges, managing cloud/AI FinOps, dialect migrations, multi-tenant data security or incident rollbacks, auditing data quality or business metrics/cohorts, engineering unstructured/RAG data pipelines, designing A/B tests and causal analyses, or building/evaluating/deploying ML, optimization, and MLOps systems. Unified router with strict progressive disclosure. Skip for simple CRUD backend features without analytical/scale/data-contract impact (use odd-build) or pure UI/UX (use uiux)."
version: 2.1.0
author: Leonel Baltazar Bravo
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [data, architecture, database-selection, throughput, data-modeling, data-pipelines, data-quality, distributed-systems, data-science, experimentation, mlops, sql, spark, duckdb, bigquery, postgres]
    related_skills: [grill, odd-build, visual-brief, systematic-debugging, qa-verify]
---

# Data Master Stack (Architecture, Engineering, Distributed Scale & Science)

Prevent **silent `exit 0` failures** across the entire data lifecycle — wrong storage physics, join fan-outs, non-idempotent backfills, split-brain writes, statistical mirages, ML data leakage, and broken prod models.

## When to Use — and When NOT to Use

- **Use when:** deciding where data should live or which DB/storage/engine fits best; optimizing write/read throughput or cloud scan costs; designing schemas, grains, SCDs, or data contracts; writing SQL/dbt/Dataform/DuckDB/Polars/Spark/Airflow/Dagster pipelines or backfills; handling distributed/streaming/high-cardinality scale; profiling/reconciling data or investigating metric discrepancies; running A/B tests, causal/statistical analyses, optimization (LP/MIP/queues), or training/evaluating/deploying ML/LLM/RAG models.
- **Do NOT use for:** standard application CRUD/business logic with no analytical, scale, or contract risk (use `odd-build`), frontend/visual layout (use `uiux`), pure app debugging (use `systematic-debugging`), or software E2E QA (use `qa-verify`).

## 1. Mode Router (Strict Progressive Disclosure)

Load **ONLY the 1–2 `references/*.md` files** matching the active job — never read the full tree upfront.

| User intent / circumstance | Load ONLY these file(s) | Scripts / assets |
| :--- | :--- | :--- |
| **"What do I do with this data?" / Pick DB / Row vs Columnar / Throughput** | `references/00-architecture-db-selection-and-throughput.md` | `assets/architecture-decision-matrix.md` |
| **Design schema, grain, Medallion, Star/OBT, SCD, Data Contracts, PII** | `references/01-modeling-and-contracts.md` | `scripts/schema_diff.py`, `assets/data-contract-template.yaml`, `assets/source-to-target-mapping.md` |
| **Tune BigQuery/Snowflake/Postgres/Oracle/Iceberg, NoSQL, Vector, Graph, Bitemporal** | `references/02-storage-nosql-vector-and-temporal.md` | — |
| **Build ingestion (CDC/batch/stream), WAP, SQL tuning, anti-fanout** | `references/03-pipelines-ingestion-and-sql-safety.md` | `scripts/sql_safety_lint.py`, `assets/pipeline-spec-template.md`, `assets/wap-pattern.sql` |
| **Pick/tune dbt, Dataform, DuckDB, Polars, Spark, Airflow/Dagster, Backfills** | `references/04-engines-and-orchestration.md` | `assets/pipeline-spec-template.md` |
| **Distributed systems, consensus/fencing, clock skew, MVCC write skew, sketches (HLL/LSH)** | `references/05-distributed-systems-and-scale-edges.md` | — |
| **Profile data, WAP assertions, 4-tier reconciliation, metric bugs & statistical traps** | `references/06-quality-reconciliation-and-stat-traps.md` | `scripts/profile_dataset.py`, `scripts/reconcile_datasets.py`, `assets/dq-assertions.sql`, `assets/dq-receipt-template.md` |
| **A/B tests, statistical inference, SRM/MDE/peeking, causal vs predictive analysis** | `references/07-experimentation-and-causal-inference.md` | `scripts/experiment_audit.py` |
| **Train/evaluate ML, DL, Time-Series, NLP/RAG/LLM, Vision, Graph, RecSys models** | `references/08-ml-modeling-leakage-and-eval.md` | `scripts/experiment_audit.py` |
| **Decide LP/MIP/Convex/Queues vs ML, or deploy/monitor ML in production (MLOps)** | `references/09-optimization-simulation-and-mlops.md` | — |
| **Cloud/AI FinOps, Oracle/Postgres↔BQ migrations, multi-tenant RLS, incident rollback** | `references/10-finops-migrations-and-security.md` | `scripts/sql_safety_lint.py` |
| **Business KPIs/cohorts/retention/BI, or unstructured PDF/doc/RAG data pipelines** | `references/11-business-metrics-and-ai-data-pipelines.md` | — |

**Deterministic Scripts (Python 3 stdlib, JSON stdout, exit `1` on blocking hazards):**
- `python3 scripts/schema_diff.py <old.json> <new.json>` — classifies `SAFE_ADDITIVE` / `WARNING` / `BREAKING_CHANGE`.
- `python3 scripts/sql_safety_lint.py <file_or_dir>` — blocks destructive SQL and flags columnar anti-patterns.
- `python3 scripts/profile_dataset.py <data.csv|jsonl> [--pk col1,col2] [--contract c.json]` — grain/null/contract profile.
- `python3 scripts/reconcile_datasets.py <src> <tgt> [--pk id] [--tol 0.001]` — 4-tier parity receipt.
- `python3 scripts/experiment_audit.py <srm|ab|fdr|drift> ...` — SRM $\chi^2$, power/z-test, Benjamini-Hochberg FDR, robust MAD/IQR shift.

## 2. Task & Invariant Lock

Before writing SQL, schemas, pipelines, or model code, **state 2 lines out loud**:
1. **Active Mode & Workload Shape** (e.g., *Storage Selection — 80% analytical scans, 50 GB/day* · *Pipeline Refactor — incremental daily* · *ML Binary Classification — imbalanced time-series*).
2. **Primary Invariant to Protect** (e.g., *Grain = 1 row/order_id* · *Idempotent partition overwrite* · *Temporal split cutoff* · *SRM pass before lift*).

## 3. Universal Non-Negotiable Operating Laws

1. **Match physics before picking hype.** Stay on PostgreSQL (with JSONB/partitioning/`pgvector`) or DuckDB + Parquet until a measured access-pattern, concurrency, or scale threshold justifies a second database or cluster.
2. **Declare grain and treat schemas as public APIs.** State what 1 row represents + enforcing PK before writing columns. Breaking changes require Expand-Contract; PII/PHI tags happen at design time.
3. **Every pipeline must be strictly idempotent and WAP-gated.** Use explicit `[window_start_utc, window_end_utc)` parameters (never hardcoded `CURRENT_DATE()`), atomic partition overwrite or deterministic `MERGE`, DLQ for malformed rows, and staging audit gates before publish.
4. **Never execute destructive SQL without explicit human consent + blast-radius proof.** `DROP`, `TRUNCATE`, or unfiltered `DELETE`/`UPDATE` require `SELECT COUNT(*)` preview and explicit approval first.
5. **Green exit codes do NOT prove valid data.** Prove grain uniqueness (`COUNT(*) == COUNT(DISTINCT pk)`), reconcile migrations across all 4 tiers (volume, key-set, nulls, `NUMERIC` checksums), and guard against Simpson's paradox, heavy-tail z-scores, and multiple-testing false positives.
6. **Never assume exactly-once delivery or synchronized clocks across nodes.** Use idempotency keys, fencing tokens against zombie workers, event-time watermarks, and probabilistic sketches when exact `COUNT(DISTINCT)` or $O(N^2)$ comparisons blow memory.
7. **Block data leakage and demand calibrated baselines.** Fit all transforms inside the training fold, use temporal or entity-group splits (never random split on time-series/users), beat a simple baseline before DL, and verify probability calibration + slice metrics.
8. **Never read A/B lift before passing SRM, MDE/power, and multiple-comparison checks** — and check whether a constrained allocation problem belongs to **LP/MIP/Convex Optimization** rather than ML.

## 4. Verification & Completion Gate (Anti-Rationalization)

- [ ] **Mechanical Gate:** Relevant script(s) (`schema_diff.py`, `sql_safety_lint.py`, `profile_dataset.py`, `reconcile_datasets.py`, `experiment_audit.py`) executed on changed specs/SQL/datasets with zero unresolved blockers.
- [ ] **Scope Honesty:** Explicitly separate **Verified** (full partition / test run), **Sampled**, and **Unchecked** scope; never extrapolate a 100-row preview into full-table parity.
- [ ] **Visual & Knowledge Closure:** For complex architecture trade-offs, multi-table DQ audits, or drift analysis, pair with `visual-brief`; persist major model/storage/pipeline decisions as ADRs at closure.
