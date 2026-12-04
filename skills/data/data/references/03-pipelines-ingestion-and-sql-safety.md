# Pipelines, Ingestion, Idempotency, WAP & SQL Safety

Run `python3 scripts/sql_safety_lint.py <file_or_dir>` on every SQL/SQLX change before hitting live warehouses.

## 1. Ingestion Mode Selector

| Mode | Best For | Watch Out For |
| :--- | :--- | :--- |
| **Incremental Watermark Pull** (`updated_at >= wm`) | SaaS APIs, OLTP replicas with indexed `updated_at` | Misses hard deletes unless soft-deleted (`deleted_at`); requires lookback overlap for clock skew & late-committing transactions |
| **Log-Based CDC** (Debezium, Datastream, Airbyte CDC) | High-volume OLTP needing hard-delete capture with low source load | Tune WAL/binlog retention; downstream MUST deduplicate at-least-once delivery by `(lsn/offset, op_ts)` |
| **Full Snapshot + Partition Stamp** | Small dims (`< 5M` rows) lacking reliable `updated_at` / delete flags | Store snapshot date to compute SCD2 diffs downstream; expensive at large scale |
| **Event Stream / Micro-Batch** (Kafka, Pub/Sub → Lake/DW) | Sub-minute freshness or clickstream/telemetry | Small-file proliferation (schedule compaction), out-of-order events, poison-pill messages |

## 2. The Idempotency Law & Watermarks

**Litmus Test:** Re-running the exact same job for logical date `2026-05-01` 3× in a row MUST leave target rows, counts, and sums **byte-identical**.
- **Atomic Partition Overwrite *(Preferred)*:** Compute complete partition `dt = :run_date` in staging and replace atomically (`INSERT OVERWRITE` / `WRITE_TRUNCATE` on `table$YYYYMMDD`).
- **Deterministic `MERGE`:** Deduplicate incoming batch on `(pk)` picking latest `(updated_at_utc, _ingested_at_utc)` first; include **partition predicate inside the `ON` clause** so target partitions prune!
- **Transaction Delete + Insert:** `BEGIN; DELETE FROM target WHERE dt = :run_date; INSERT INTO target SELECT ...; COMMIT;` (Postgres/Oracle).
- **Never use bare `INSERT INTO target SELECT ...`** — the first retry silently doubles every metric.
- **Explicit Window Params + Lookback + DLQ:** Always inject `[window_start_utc, window_end_utc)` from orchestrator (never hardcoded `CURRENT_DATE()` / `NOW()`, which corrupts backfills). Reprocess a bounded lookback (`window_start_utc - lookback`) for late events. Route unparseable rows to `bronze.<source>_dlq` (`raw_payload`, `error_reason`, `batch_id`, `failed_at_utc`) and hard-fail only if `dlq_ratio > threshold`.

## 3. Write-Audit-Publish (WAP) Flow (`assets/wap-pattern.sql`)

1. **Write:** Land transformed output in isolated staging (`staging.<table>__<run_id>` or Iceberg/Nessie WAP branch).
2. **Audit:** Run blocking quality assertions (`references/06-quality-reconciliation-and-stat-traps.md`) — 0 PK dupes, non-zero volume in band, 0 required nulls, checksum parity.
3. **Publish:** Atomically swap/merge into production only if ALL Tier-1 checks pass; on failure abort publish, keep staging for forensics, and alert.

## 4. Destructive SQL Consent Gate (Hard Block)

Before executing `DROP TABLE/VIEW/SCHEMA/DATABASE`, `TRUNCATE`, or `DELETE`/`UPDATE` without a narrow verified `WHERE` predicate (or `WHERE 1=1`):
1. Run `SELECT COUNT(*)` with the exact target `WHERE` predicate first to prove blast radius.
2. Obtain **explicit user confirmation** naming exact environment, dataset/DB, table, and affected row count.
3. Prefer soft-delete flags, partition detach with snapshot, or Time Travel clones over blind destruction.

## 5. Columnar SQL Performance & Anti-Fanout Discipline

| Anti-Pattern | Failure / Cost Mode | Fix |
| :--- | :--- | :--- |
| `SELECT *` on columnar stores | Bills & scans every column; breaks downstream on schema changes | Project explicit column lists at every layer |
| Non-sargable predicate (`WHERE DATE(ts) = '...'`, `YEAR(dt) = 2026`) | Defeats partition pruning & index range scans | Half-open raw bounds: `WHERE ts >= TIMESTAMP '2026-05-01 00:00:00 UTC' AND ts < TIMESTAMP '2026-05-02 00:00:00 UTC'` |
| `NOT IN (SELECT col FROM ...)` | Silently returns **0 rows** if subquery emits a single `NULL`! | Use `NOT EXISTS (...)` or `LEFT JOIN ... WHERE right.key IS NULL` |
| `UNION` when inputs are disjoint | Forces expensive global `DISTINCT` shuffle across all columns | Use `UNION ALL`; deduplicate explicitly only when required |
| Inner `ORDER BY` in CTE without `LIMIT` | Burns distributed sort memory and is discarded externally | Drop inner `ORDER BY` unless paired with `LIMIT` / window frame |
| Self-join for latest-row-per-entity | Doubles scan bytes & shuffle cost | `QUALIFY ROW_NUMBER() OVER (PARTITION BY id ORDER BY updated_at DESC) = 1` |
| Unbounded `CROSS JOIN` | Cartesian `N × M` explosion | Bind explicit `ON` keys or pre-filter tiny date spines |

**Anti-Fanout Join Rule:** Before every `JOIN`, state cardinality (`1:1`, `N:1`, `1:N`, `M:N`). For `1:N` lookups (e.g., `orders -> discounts`), **pre-aggregate the right-hand CTE to the left-hand grain** (`GROUP BY order_id`) BEFORE joining, and assert `post_join_rows == driving_rows` in staging.

## 6. Copy-Ready Production SQL Idioms

### Deterministic Idempotent `MERGE` (Deduplicated + Partition-Pruned `ON`)
```sql
MERGE INTO silver.fct_orders AS tgt
USING (
    -- Deduplicate at-least-once bronze rows BEFORE merging
    SELECT order_id, customer_id, status, amount_cents, event_at_utc, updated_at_utc
    FROM bronze.raw_orders
    WHERE event_at_utc >= TIMESTAMP :window_start_utc
      AND event_at_utc <  TIMESTAMP :window_end_utc
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY order_id
        ORDER BY updated_at_utc DESC, _ingested_at_utc DESC
    ) = 1
) AS src
ON  tgt.order_id = src.order_id
-- CRITICAL: partition predicate inside ON so target scans only affected partitions
AND tgt.event_at_utc >= TIMESTAMP :window_start_utc
AND tgt.event_at_utc <  TIMESTAMP :window_end_utc
WHEN MATCHED AND src.updated_at_utc >= tgt.updated_at_utc THEN
    UPDATE SET status = src.status, amount_cents = src.amount_cents, updated_at_utc = src.updated_at_utc
WHEN NOT MATCHED THEN
    INSERT (order_id, customer_id, status, amount_cents, event_at_utc, updated_at_utc)
    VALUES (src.order_id, src.customer_id, src.status, src.amount_cents, src.event_at_utc, src.updated_at_utc);
```

### Anti-Fanout `1:N` Join & Null-Safe Anti-Join (`NOT EXISTS`)
```sql
WITH discounts_by_order AS (
    -- Collapse 1:N discounts to order grain BEFORE joining
    SELECT order_id, SUM(discount_cents) AS total_discount_cents, COUNT(*) AS discount_count
    FROM silver.order_discounts
    GROUP BY order_id
)
SELECT
    o.order_id,
    o.gross_cents - COALESCE(d.total_discount_cents, 0) AS net_cents
FROM silver.fct_orders AS o
LEFT JOIN discounts_by_order AS d
    ON o.order_id = d.order_id
WHERE o.event_at_utc >= TIMESTAMP :window_start_utc
  AND o.event_at_utc <  TIMESTAMP :window_end_utc
  -- Null-safe exclusion (NEVER use NOT IN when subquery can emit NULL!)
  AND NOT EXISTS (
      SELECT 1 FROM silver.test_accounts AS t
      WHERE t.customer_id = o.customer_id
  );
```
