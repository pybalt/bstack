# Data Quality, 4-Tier Reconciliation & Statistical Auditing Traps

Green pipeline logs do NOT prove valid data. Verify invariants deterministically (`scripts/profile_dataset.py`, `scripts/reconcile_datasets.py`, `scripts/experiment_audit.py`) and record proof in `assets/dq-receipt-template.md`.

## 1. The 6 DQ Pillars & Severity Tiers

| Pillar | Check | Default Severity |
| :--- | :--- | :--- |
| **1. Uniqueness (Grain)** | `COUNT(*) - COUNT(DISTINCT pk) = 0` | **Tier 1 Hard Fail (Block Publish)** |
| **2. Completeness** | Required keys/measures `null_rate = 0`; optional cols in band | **Tier 1** (required) / **Tier 2 Warn** (optional) |
| **3. Validity (Domain)** | Enums, non-negative money (`amount_cents >= 0`), ISO codes | **Tier 1 Hard Fail** or **Route to DLQ** |
| **4. Timeliness (Freshness)** | `NOW_UTC - MAX(event_at_utc) <= sla_max_lag` | **Tier 2 Warn** → Escalate on SLA breach |
| **5. Consistency (Integrity)** | `orphan_fk_count = 0`; `shipped_at >= ordered_at` | **Tier 1** (core FKs) / **Tier 2** (late dim) |
| **6. Volume & Drift** | Non-zero partition + robust shift check vs baseline | **Tier 1** (0 rows) / **Tier 2** (shift warn) |

**Zero-Row Failure Convention (`assets/dq-assertions.sql`):** Write every SQL assertion so **0 rows returned = PASS** and `>= 1` rows = FAIL (portable across dbt singular tests, Dataform assertions, Airflow `SQLCheckOperator`, and DuckDB).

## 2. The 4-Tier Reconciliation Protocol (Refactors & Migrations)

Never declare parity from `COUNT(*)` alone. Compare source vs target over identical `[start_utc, end_utc)` windows:
1. **Tier 1 — Volume Parity:** `source_rows == target_rows` per partition date (or documented intentional dedup delta).
2. **Tier 2 — Key-Set Parity:** `EXCEPT` / `MINUS` on `primary_key` in **both directions** (`src - tgt` AND `tgt - src` = `0`).
3. **Tier 3 — Null & Cardinality Parity:** Per-column `null_count` and `COUNT(DISTINCT col)` delta = `0` unexpected shifts.
4. **Tier 4 — Numeric Checksum Parity:** `SUM`, `MIN`, `MAX`, `AVG` on key measures (exact for integers/`NUMERIC`; `|delta| <= tol` for floats).

## 3. Silent Corruption SQL Triage Playbook

| Symptom | Most Likely Root Cause | Fast Diagnostic |
| :--- | :--- | :--- |
| Target rows `> 1.0×` source | **`1:N` join fan-out** or SCD2 join using `BETWEEN` | `GROUP BY pk HAVING COUNT(*) > 1`; inspect which joined table multiplies keys |
| 29 days match, **1 boundary day off** | **Timezone / DST mismatch** or inclusive `<=` instead of half-open `<` | Compare hourly bucket counts around `00:00` and `03:00` UTC |
| Target rows slightly `<` source | **`INNER JOIN` dropping null/orphan FKs** or **`NOT IN (SELECT ...)` NULL trap** | Swap `INNER → LEFT JOIN` and count `WHERE right.pk IS NULL` |
| Totals off by **pennies** across millions of rows | **`FLOAT64` rounding** vs fixed-point `NUMERIC` / integer cents | Cast to `NUMERIC` or minor integer units (`INT64` cents) before summing |
| Sudden **0 rows** while job is green | Upstream lag + hardcoded `CURRENT_DATE()` or silent empty file | Check upstream watermark lag and enforce `row_count > 0` WAP circuit breaker |
| Metric spikes **2×–10×** on specific dates | **Non-idempotent `INSERT INTO` replay** | Inspect `_ingested_at_utc` multiplicity per PK |

## 4. Statistical & Sampling Traps in Data Audits (`MIT 18.05`, `Data 100`, `CS329S`)

- **Simpson's Paradox & Mix Shift:** An aggregate KPI (conversion, latency, mortality) can look healthy or improve globally while **every single subgroup gets worse** due to traffic/segment mix shift! Always stratify audits across top business slices (`country`, `platform`, `plan_tier`).
- **Multiple Testing Alarm Storm:** Running 50 independent `p < 0.05` drift checks guarantees **~2.5 false alerts every single batch**. Control false discoveries with **Benjamini-Hochberg FDR** (`python3 scripts/experiment_audit.py fdr`).
- **Heavy-Tailed Metrics Break Mean & Z-Scores (`±2.5σ`):** Revenue, latency, and claim amounts are right-skewed / power-law; a single whale blows up standard deviation and hides genuine median degradation. Use **Median + MAD / IQR**, log-transform, **Bootstrap CIs**, or **PSI** (`python3 scripts/experiment_audit.py drift`).
- **Missingness Is Rarely Random (`MCAR` vs `MAR` vs `MNAR`):** Before imputing or dropping nulls, test whether missingness correlates with target/subgroups (e.g., high-income users skipping income fields or failed telemetry on low-end Android devices). Naive mean/zero imputation distorts variance and biases downstream BI/ML!
- **Denominator Drift & Survivorship Bias:** Auditing only surviving/active accounts ignores churned cohorts; changing denominator filters silently shifts rates — lock exact numerator/denominator SQL in the Gold contract.

## 5. Cross-Engine DQ Tools Map

- **dbt:** `data_tests` (`unique`, `not_null`, `accepted_values`, `relationships`, `dbt_utils.unique_combination_of_columns`, `source freshness`, `store_failures: true`).
- **Dataform (BigQuery):** Inline `assertions: { uniqueKey, nonNull, rowConditions }` + standalone `.sqlx` `type: "assertion"` wired into `dependencies`.
- **Soda / Great Expectations:** Best for raw lakes, Spark/Python jobs, or external sources lacking dbt/Dataform.
- **Visual Reporting:** Pair multi-table DQ audits and drift reviews with `visual-brief` (`heatmap` for table × pillar health, `funnel` for stage retention, `histogram`/`boxplot` for drift, `waterfall` for reconciliation variance).
