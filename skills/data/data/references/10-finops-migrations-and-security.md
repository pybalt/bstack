# Cloud/AI FinOps, Dialect Migrations, Multi-Tenant Security & Incident Rollback

## 1. Cloud & AI FinOps Traps (Where Bills Explode Silently)

| Trap | Why It Burns Cash | Guardrail / Fix |
| :--- | :--- | :--- |
| **`LIMIT 10` on BigQuery / Athena** | Scans and bills the **entire table/partition** before discarding rows (plus 10 MB minimum billed per table!) | Preview via table metadata / `TABLESAMPLE` / partition filter; always dry-run `totalBytesProcessed` first |
| **Cross-Region / Egress Transfers** | Pulling S3/GCS across regions or clouds costs `$0.08–$0.12/GB` (`50 TB` = `$4k–$6k` in network fees alone) | Co-locate compute and storage in the **exact same region**; compress Parquet before cross-boundary transfers |
| **High-QPS BI on On-Demand DW** | 500 daily dashboard loads scanning a 5 TB BigQuery table burns `$12k+/day` | Pre-aggregate into Gold rollup/OBT tables, enable BI Engine / cached results, or move to Autoscale Slots |
| **Snowflake Warehouse Oversizing & Idle** | Scaling `S → XL` only pays off if the query parallelizes; long `AUTO_SUSPEND` (600s+) bills idle credits | Set `AUTO_SUSPEND = 60`, isolate BI vs ETL warehouses, profile spill-to-disk before upsizing |
| **Small-File API Tax (S3/GCS)** | Millions of tiny JSON/Parquet files inflate `PUT`/`LIST` API bills and choke query planning | Buffer streams and compact into `128–512 MB` Parquet files |
| **Row-by-Row LLM / Embedding Pipelines** | Calling LLM APIs over 500k raw rows without dedup or batching multiplies spend `10–50×` | Deduplicate by content hash first, pre-filter with cheap rules/classifiers, use **Batch API (50% off)** & prompt caching |

## 2. Legacy-to-Cloud Dialect Migration Traps (Oracle / Postgres / SQL Server ↔ BQ / Snowflake)

Never assume SQL types or operators behave identically across engines:
- **Oracle `''` (Empty String) == `NULL`:** Migrating Oracle → Postgres/BigQuery/Snowflake flips `''` vs `NULL`, silently changing `COUNT(col)`, `IS NULL`, `COALESCE`, joins, and row hashes! Normalize empty strings (`NULLIF(TRIM(col), '')`) explicitly on both sides during reconciliation.
- **Oracle `DATE` Stores Time (`HH:MM:SS`):** Mapping Oracle `DATE` to ANSI/BigQuery `DATE` silently **truncates timestamps to midnight** — map to `DATETIME`/`TIMESTAMP` unless proven date-only. Map unconstrained Oracle `NUMBER` to `NUMERIC`/`BIGNUMERIC`, never `FLOAT64`.
- **Integer Division & Rounding Divergence:** Postgres/SQL Server compute `5 / 2 = 2` (integer truncation!) while BigQuery/Oracle compute `2.5`; Banker's rounding (`ROUND_HALF_EVEN`) vs commercial (`ROUND_HALF_UP`) creates cent drift across millions of rows — pin explicit float/numeric casts and rounding mode.
- **Collations, `CHAR(N)` Padding & Unicode (NFC vs NFD):** Fixed `CHAR(10)` pads trailing spaces; case-insensitive collations (MySQL/SQL Server default) vs case-sensitive (Postgres/BigQuery) alter `DISTINCT` and `JOIN`; `"José"` in NFC vs NFD fails equality — enforce UTF-8, `TRIM()`, and NFC normalization in Silver.
- **Zero-Downtime Cutover Sequence:** Bulk snapshot + CDC sync -> continuous lag monitoring -> 4-tier shadow parity (`references/06-quality-reconciliation-and-stat-traps.md`) -> read cutover -> write cutover with reverse-CDC rollback window.

### Cross-Dialect Gotchas Matrix (Oracle / Postgres / BigQuery / Snowflake)

| Construct | Oracle | PostgreSQL | BigQuery | Snowflake |
| :--- | :--- | :--- | :--- | :--- |
| **Empty string `''`** | Treated as **`NULL`**! | Distinct from `NULL` | Distinct from `NULL` | Distinct from `NULL` |
| **`DATE` column** | Includes **`HH:MM:SS`**! | Date only (`YYYY-MM-DD`) | Date only (`YYYY-MM-DD`) | Date only (`YYYY-MM-DD`) |
| **Integer division `5 / 2`** | `2.5` (float/number) | **`2`** (truncates!) | `2.5` (`FLOAT64`) | `2.5` (`NUMBER`) |
| **Null coalescing** | `NVL(a, b)` / `COALESCE` | `COALESCE(a, b)` | `COALESCE(a, b)` | `COALESCE(a, b)` |
| **Window top-1 filter** | Subquery + `ROW_NUMBER()` | Subquery + `ROW_NUMBER()` | `QUALIFY ROW_NUMBER()...=1` | `QUALIFY ROW_NUMBER()...=1` |
| **Time Travel rollback** | `AS OF TIMESTAMP` (Undo) | PITR / snapshot clone | `FOR SYSTEM_TIME AS OF` | `AT(TIMESTAMP => ...)` |

## 3. Multi-Tenant Security, True Anonymization & AI/SQL Guardrails

- **Enforce Multi-Tenant Isolation at the Engine Layer:** Never rely solely on app code or LLM prompts to remember `WHERE tenant_id = ?` — one missed predicate leaks Customer A to Customer B! Enforce **Row-Level Security (RLS)** and **Column-Level Security (CLS)** inside the database/warehouse and partition vector indexes by tenant:

```sql
-- PostgreSQL engine-enforced Multi-Tenant Row-Level Security (cannot be bypassed by app queries)
ALTER TABLE gold.invoices ENABLE ROW LEVEL SECURITY;
ALTER TABLE gold.invoices FORCE ROW LEVEL SECURITY;

CREATE POLICY tenant_isolation_policy ON gold.invoices
    USING (tenant_id = current_setting('app.current_tenant_id', true)::uuid);
```

- **Dropping Name/Email Does NOT Anonymize Data:** Quasi-identifiers (`ZIP + birth_date + gender`) uniquely re-identify most individuals, and unsalted `MD5`/`SHA256` on emails/IDs are trivially reversed by rainbow tables. Use **keyed HMAC-SHA256 with a vaulted secret salt** (`hmac.new(secret_key, email.lower().encode(), hashlib.sha256).hexdigest()`), enforce small-cell suppression (`HAVING COUNT(*) >= k`) on published aggregates, and separate raw PII into restricted vaults.
- **Text-to-SQL & Untrusted Data Safety:** Any LLM agent querying live data MUST run through a **least-privilege read-only role/view with RLS + query timeout (`SET statement_timeout = '15s'`) + `maximum_bytes_billed` cap** — and treat cell values/external CSVs strictly as untrusted data (never executable instructions).

## 4. Data Incident Response, Blast Radius & Safe Rollback

When corrupted data hits production:
1. **Stop the bleeding first:** Pause downstream orchestrator schedules & reverse-ETL syncs (CRM, billing, webhooks) so bad rows stop propagating.
2. **Trace full lineage blast radius:** Map upstream root cause AND every downstream consumer (Silver → Gold → BI dashboards → ML feature stores → external exports).
3. **Prefer atomic rollback over crisis `DELETE`s:** Restore prior state via **Time Travel** (`FOR SYSTEM_TIME AS OF` / Snowflake `AT(TIMESTAMP => ...)`), **Iceberg/Delta snapshot rollback**, or partition clone swap — verify backup/PITR retention *before* migrations!
4. **Replay & Prove Parity:** Fix root cause in code, replay affected partitions through WAP staging, issue a 4-tier Reconciliation Receipt, and document the postmortem/ADR.
