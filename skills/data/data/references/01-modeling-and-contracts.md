# Core Data Modeling, SCDs, Schema Evolution & Data Contracts

## 1. The Grain-First Law

Before naming columns or picking an engine, write a **one-line grain statement**:
- **Good:** `"One row per payment_attempt_id (immutable event)"` · `"One row per customer_id per UTC calendar date (daily snapshot)"`
- **Bad:** `"Payment data"` · `"Customer metrics"` (ambiguous grain guarantees silent join fan-outs downstream)

Every Silver and Gold table MUST specify:
1. **Natural / Business Key** (e.g., `order_id`, `line_number`).
2. **Deterministic Surrogate Key** (hash of canonicalized natural key + source system when integrating multiple sources: `sha256(concat_ws('|', source_sys, coalesce(cast(id as string), '')))`).
3. **Time Semantics:** Separate `event_at_utc` (business occurrence), `updated_at_utc` (source mutation), and `_ingested_at_utc` (warehouse arrival). Store **UTC only**; convert to local time strictly in the presentation layer.

## 2. Logical Model Selector (Star Schema vs OBT vs 3NF vs Data Vault)

| Pattern | Best Fit | Avoid When | Trade-Off |
| :--- | :--- | :--- | :--- |
| **Kimball Star Schema** *(Facts + Conformed Dims)* | Shared enterprise BI, reusable dimensions (`dim_customer`, `dim_date`), multi-fact drill-across | Tiny single-use mart with 1 consumer | Clean single source of truth; moderate join overhead in legacy BI |
| **One Big Table (OBT)** *(Wide Gold mart)* | Columnar cloud DWs (BigQuery, Snowflake, DuckDB) serving BI dashboards or ML feature exports | Canonical source-of-truth layer where dim updates must propagate cleanly | Fastest analytical scan & simplest BI SQL; build Gold OBT *from* Silver facts/dims, never raw Bronze |
| **Normalized 3NF (OLTP / Silver Core)** | Transactional DBs (Postgres, Oracle), strict referential integrity, high write concurrency | Wide analytical scans across 10+ tables | Eliminates update anomalies; requires Gold rollups for analytics |
| **Data Vault 2.0** *(Hubs, Links, Satellites)* | Regulated multi-ERP integration requiring full historical lineage and parallel team ingestion | Small/mid teams (< 10 DEs) or fast-moving product analytics | High auditability; heavy join complexity and boilerplate |

## 3. Medallion Layer Contracts (Bronze → Silver → Gold)

| Layer | Purpose | Allowed Transforms | Immutability / Idempotency |
| :--- | :--- | :--- | :--- |
| **Bronze (Raw)** | Replayable landing zone matching raw payloads | None to business values; add `_ingested_at_utc`, `_batch_id`, `_source_system`. Keep raw JSON/strings if schema drifts. | Append-only or partition-immutable; never edit historical facts in place |
| **Silver (Conformed)** | Clean, deduplicated, typed entities at declared grain | Cast types, normalize UTC, dedupe on natural key, standardize enums, quarantine malformed rows to DLQ | Deterministic & replayable from Bronze; enforced PK uniqueness |
| **Gold (Serving / Mart)** | Consumer-ready Star facts/dims, OBT, or ML features | Joins across Silver entities, conformed KPI definitions, pre-aggregations | Contract-governed (SLA, owner, breaking-change protection) |

## 4. Fact Taxonomy & Slowly Changing Dimensions (SCD)

- **Transaction Fact:** 1 row per event (`fct_payments`). Additive measures (`amount_cents`, `quantity`).
- **Periodic Snapshot Fact:** 1 row per entity per interval (`fct_balance_daily`). **Semi-additive** — NEVER sum balances across dates!
- **Accumulating Snapshot Fact:** 1 row per lifecycle (`ordered_at`, `paid_at`, `shipped_at`, `delivered_at`), updated via `MERGE`.
- **SCD Type 1:** Overwrite in place (typos, current contact). **SCD Type 2:** Close old version (`valid_to_utc`, `is_current=false`) and insert new version for point-in-time attribution. **SCD Type 6:** Type 2 history rows + `current_<attr>` column updated across all historical rows.

```sql
-- Canonical SCD Type 2 Point-in-Time Join (HALF-OPEN interval — NEVER BETWEEN!)
SELECT f.order_id, f.event_at_utc, d.plan_tier AS plan_tier_at_order_time
FROM silver.fct_orders AS f
LEFT JOIN silver.dim_customer_scd2 AS d
  ON f.customer_id = d.customer_id
 AND f.event_at_utc >= d.valid_from_utc
 AND f.event_at_utc <  COALESCE(d.valid_to_utc, TIMESTAMP '9999-12-31 00:00:00 UTC');
```

## 5. Schema Evolution, Data Contracts & PII/PHI Governance

Run `python3 scripts/schema_diff.py <old.json> <new.json>` before merging schema PRs:
- **`SAFE_ADDITIVE`:** Adding nullable column (or with default), relaxing `NOT NULL` → nullable.
- **`WARNING`:** Widening numeric/string types (`INT32`→`INT64`), adding enum values (verify downstream `CASE`/`ELSE` & Avro/Parquet readers).
- **`BREAKING_CHANGE` (Never in place!):** Drop/rename column, narrow/change type family, tighten to `NOT NULL` without backfill proof, change grain/PK/unit (`dollars`→`cents`)/timezone.
- **Expand-Contract Migration (3 releases):** (1) **Expand** adding new column alongside deprecated column (populate both, publish sunset date); (2) **Migrate** downstream readers & verify 0 reads in warehouse query history (`INFORMATION_SCHEMA.JOBS`) for 7–14 days; (3) **Contract** drop old column or expose a thin `v1` compatibility view while advancing table to `v2`.
- **Data Contract (`assets/data-contract-template.yaml`):** Must pin Identity/Owner, Grain/Keys, Freshness/Volume SLAs, Schema/Units/TZ, Privacy/Retention (`public|internal|confidential|pii|pci|phi`), and Deprecation notice.
- **PII / PHI Hygiene:** Isolate direct identifiers in a restricted vault (`restricted.dim_user_pii`) joined only by authorized roles; use salted pseudonymized `user_key` in Gold marts; support GDPR/right-to-erasure via crypto-shredding or partitioned deletes.
