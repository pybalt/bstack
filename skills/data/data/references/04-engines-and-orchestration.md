# Transformation Engines, Orchestration & Safe Backfills

Pick the simplest engine matching data size — never spin up Spark for a 2 GB dataset DuckDB or Polars finishes in 1.5 seconds on one machine.

## 1. Transformation Engine Sizing Matrix

| Dataset Size / Workload | Preferred Engine | Why |
| :--- | :--- | :--- |
| `< 50 GB` local / CI / single-node | **DuckDB** (SQL) or **Polars** (Python) | Vectorized columnar execution, out-of-core Parquet streaming, zero cluster cold-start |
| `10 GB – 100+ TB` warehouse SQL | **dbt** or **Dataform** (BigQuery / Snowflake / Databricks / Postgres) | Pushdown compute, declarative DAG lineage, native incremental & assertion tests |
| `> 100 GB` complex Python/ML/unstructured/distributed shuffles | **Apache Spark / PySpark** | Distributed shuffles, Iceberg/Delta native writes, Adaptive Query Execution (AQE) |

## 2. Per-Engine Survival Playbooks

- **dbt & Dataform:** Enforce `staging → intermediate → marts` layering (`staging` reads raw Bronze 1:1 for casting/renaming only). Guard incremental models with `{% if is_incremental() %}` / `${ when(incremental(), ...) }` filtering the **partition key** with a bounded lookback (`>= DATE_SUB(max_dt, INTERVAL 3 DAY)`). Declare `unique_key`, `partition_by`, and `incremental_strategy` (`insert_overwrite` for date-partitioned facts; `merge` for mutable entities). Run Slim CI (`dbt build --select state:modified+ --defer`). Avoid business logic hidden in macros/UDFs when plain SQL stays optimizer-friendly.
- **DuckDB:** Query Parquet/CSV/JSON directly with pushdown (`read_parquet('s3://.../dt=*/*.parquet', hive_partitioning=true)`). Pin `SET memory_limit='4GB'; SET temp_directory='/tmp/duckdb_spill';` for deterministic out-of-core runs on bounded containers. Use locally for unit tests and WAP dry-runs on Parquet slices before touching cloud DWs.
- **Polars:** Always use the **Lazy API** (`pl.scan_parquet(...) → .filter(...) → .select(...) → .sink_parquet(...)`) for predicate/projection pushdown and streaming memory bounds. Never call `.map_elements()` / Python row loops in hot paths — compose native Polars expressions.
- **Apache Spark / PySpark:**
  - **Kill Python row UDFs:** Native `pyspark.sql.functions` run vectorized in JVM/Photon; Python row UDFs serialize every row over socket (`10–100×` slower). Fall back to `pandas_udf` (Arrow vectorized) only if native expressions cannot express the math.
  - **Enable AQE:** `spark.sql.adaptive.enabled=true`, `coalescePartitions.enabled=true`, `skewJoin.enabled=true`.
  - **Broadcast small dims:** `broadcast(dim_df)` for dims `< 50–100 MB` to skip network shuffles.
  - **Defeat key skew & driver OOMs:** Split/filter skewed keys (`NULL`, `'unknown'`) or salt join keys (`concat(key, '_', floor(rand()*16))`); never call `.collect()` / `.toPandas()` without `.limit(N)` or pre-aggregation.

### Copy-Ready Engine Idioms

```sql
-- dbt Incremental Model (BigQuery / Snowflake / Iceberg): partition-pruned lookback + deterministic dedup
{{ config(
    materialized='incremental',
    incremental_strategy='insert_overwrite',
    partition_by={'field': 'event_date', 'data_type': 'date'},
    cluster_by=['tenant_id', 'event_type'],
    on_schema_change='fail'
) }}
SELECT event_id, tenant_id, event_type, DATE(event_at_utc) AS event_date, amount_cents
FROM {{ ref('stg_events') }}
{% if is_incremental() %}
WHERE DATE(event_at_utc) >= DATE_SUB(_dbt_max_partition, INTERVAL 3 DAY)
{% endif %}
QUALIFY ROW_NUMBER() OVER (PARTITION BY event_id ORDER BY updated_at_utc DESC) = 1
```

```python
# Polars Lazy API: streaming projection + predicate pushdown (bounded RAM, zero Python row loops)
import polars as pl

(
    pl.scan_parquet("data/bronze/events/dt=*/part-*.parquet", hive_partitioning=True)
    .filter(pl.col("event_date").is_between(pl.date(2026, 5, 1), pl.date(2026, 5, 7)))
    .group_by(["tenant_id", "event_date"])
    .agg(
        pl.col("amount_cents").sum().alias("gross_cents"),
        pl.col("user_id").n_unique().alias("active_users"),
    )
    .sink_parquet("data/gold/daily_tenant_metrics.parquet")
)
```

```sql
-- DuckDB bounded-memory out-of-core Parquet aggregation (CI / local WAP dry-run)
SET memory_limit = '4GB';
SET temp_directory = '/tmp/duckdb_spill';
COPY (
    SELECT tenant_id, DATE_TRUNC('day', event_at_utc) AS event_day, SUM(amount_cents) AS gross_cents
    FROM read_parquet('bronze/events/dt=*/*.parquet', hive_partitioning = true)
    WHERE dt >= '2026-05-01' AND dt < '2026-05-08'
    GROUP BY 1, 2
) TO 'gold/daily_tenant_metrics.parquet' (FORMAT PARQUET, COMPRESSION ZSTD);
```

```python
# PySpark: AQE + skew handling + broadcast small dim (NEVER row-wise Python UDFs!)
from pyspark.sql import functions as F

spark.conf.set("spark.sql.adaptive.enabled", "true")
spark.conf.set("spark.sql.adaptive.coalescePartitions.enabled", "true")
spark.conf.set("spark.sql.adaptive.skewJoin.enabled", "true")

joined = (
    fact_df.filter(F.col("event_date") == run_date)
    .join(F.broadcast(dim_small_df.select("plan_id", "plan_tier")), on="plan_id", how="left")
)
```

## 3. Orchestrator Idioms & DAG Hygiene

| Orchestrator | Mental Model | Production Rules |
| :--- | :--- | :--- |
| **Airflow / Cloud Composer** | Task DAGs by `data_interval_start`/`end` | Top-level DAG parse `< 2s` (**zero DB/HTTP calls at import time!**); TaskFlow API, **Deferrable Operators** for sensors (frees worker slots), `max_active_runs`, and `pool` caps |
| **Dagster** | Software-Defined Assets | Model tables as `@asset` + `DailyPartitionsDefinition`, attach `@asset_check` for WAP gates, swap prod warehouse for DuckDB in tests via `IOManager` |
| **Prefect** | Dynamic Python flows/tasks | `@task(retries=3, retry_delay_seconds=exponential_backoff(10))`, result persistence for resume-on-failure, concurrency tags for external APIs |

**Universal DAG Hygiene:** Thin orchestrator / fat compute (never crunch GBs inside Airflow scheduler/worker pods); explicit `execution_timeout` + bounded retries with exponential backoff + jitter; respect API HTTP `429` (`Retry-After`); actionable failure alerts (`dag_id`, `task_id`, `logical_date`, `run_id`, log URL, runbook).

## 4. Safe Chunked Backfill Protocol (5 Steps)

1. **Dry-run 1 partition first:** Run a single historical date into staging; inspect `bytes_scanned`, duration, and DQ checks; extrapolate total cost (`single_day_cost × total_days`) and confirm budget.
2. **Audit downstream blast radius:** Check whether downstream incremental models or BI extracts consume the table and need coordinated replay.
3. **Chunk with concurrency caps:** Run bounded batches (7–30 days/chunk) with `max_active_runs = 2..4` on a low-priority slot/pool so scheduled prod SLAs never starve.
4. **Control alert noise:** Mute non-critical downstream freshness fan-out alerts during planned replays — **never** disable Tier-1 WAP circuit breakers.
5. **Post-backfill reconciliation:** Verify zero missing calendar dates across the range plus source-vs-target 4-tier parity (`references/06-quality-reconciliation-and-stat-traps.md`).
