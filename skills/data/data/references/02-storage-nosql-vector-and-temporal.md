# Engine Storage Physics, NoSQL, Vector/Spatial, Graph & Temporal Edges

## 1. Warehouse & Table-Format Storage Physics

| Engine / Format | Partitioning & Clustering Rule | Critical Storage Guardrail |
| :--- | :--- | :--- |
| **BigQuery** *(Serverless Columnar)* | Partition tables `> 1 GB` by `DATE`/`TIMESTAMP`; cluster up to **4 cols** ordered by **dominant filter -> join key -> GROUP BY**. | Set `require_partition_filter = true` on tables `> 50 GB`. Store money as `NUMERIC`/`BIGNUMERIC` or integer cents (`INT64`) — **never `FLOAT64`**. Use `STRUCT`/`ARRAY` for tightly coupled `1:N` children to avoid shuffle joins. |
| **Snowflake** *(Micro-Partitions 50–500 MB)* | Natural time-order inserts auto-prune. Skip manual `CLUSTER BY` under `1 TB`; on multi-TB tables with high overlap (`SYSTEM$CLUSTERING_INFORMATION`), order **low-to-high cardinality**. | Use zero-copy `CLONE` for WAP staging; reserve Search Optimization Service for selective point lookups. |
| **PostgreSQL & Oracle** *(Row-Store OLTP)* | Declarative `PARTITION BY RANGE (event_at_utc)` on append-heavy tables `> 50–100M` rows for instant `DETACH`/`DROP` without `VACUUM` storms. | Composite B-Tree order = **Equality first, Range last** + `INCLUDE (...)` for index-only scans. **BRIN** (Postgres) for physically ordered timestamps (`~1000×` smaller than B-Tree). **GIN** for `JSONB`/arrays. Oracle Bitmap indexes **only** on low-cardinality read-mostly DW tables (never concurrent OLTP). |
| **Iceberg & Delta Lake** | Iceberg hidden partitioning (`days(ts)`, `bucket(16, tenant_id)`). Z-Order or Liquid Clustering on top 2–3 filter keys. | Compact small streaming files into **128–512 MB Parquet files** (`rewrite_data_files` / `OPTIMIZE`); schedule `expire_snapshots` / `VACUUM` keeping `7–14` days time-travel retention. |
| **Parquet / ClickHouse Zone Maps** | Sort physical files by `(low_cardinality_filter, event_time)`. | Sorting by random UUIDs destroys RLE/dictionary compression and widens every row-group's `[min, max]` zone map so predicate pushdown skips `0%` of files (`CMU 15-721`). |

```sql
-- BigQuery: enforced partition filter + 4-column cluster + fixed-point money
CREATE TABLE IF NOT EXISTS silver.fct_payments (
    payment_id    STRING    NOT NULL,
    tenant_id     STRING    NOT NULL,
    status        STRING    NOT NULL,
    event_at_utc  TIMESTAMP NOT NULL,
    amount_cents  INT64     NOT NULL
)
PARTITION BY DATE(event_at_utc)
CLUSTER BY tenant_id, status, payment_id
OPTIONS (require_partition_filter = true, partition_expiration_days = 730);
```

## 2. Relational Edge Cases Frequently Missed

- **`NULL != NULL` in SQL `UNIQUE` Constraints:** Standard SQL (and default Postgres `< 15`) allows **unlimited duplicate rows** for `(tenant_id, external_ref)` whenever `external_ref IS NULL`. Fix with `UNIQUE NULLS NOT DISTINCT` (Postgres 15+) or a partial unique index:

```sql
-- Postgres 15+: prevents duplicate (tenant_id, NULL) rows cleanly
ALTER TABLE silver.invoices
    ADD CONSTRAINT uq_invoices_tenant_extref
    UNIQUE NULLS NOT DISTINCT (tenant_id, external_ref);

-- Postgres append-only timestamp index (~1000x smaller than B-Tree)
CREATE INDEX idx_audit_log_brin ON audit_log USING BRIN (event_at_utc) WITH (pages_per_range = 32);
```

- **Bitemporal Modeling (`valid_time` vs `transaction_time`):** Healthcare claims, payroll, and finance receive **retro-dated corrections** (*"on May 10 we learned the April 2 policy expired on April 1"*). Standard SCD2 overwrites knowledge history; when auditability requires reproducing *"what did we know on April 5 about April 2?"*, store BOTH `[valid_from_utc, valid_to_utc)` (business truth) AND `[recorded_from_utc, recorded_to_utc)` (system knowledge):

```sql
-- Bitemporal "As-Of" query: what the system knew at :as_of_knowledge about business date :as_of_valid
SELECT policy_id, coverage_tier
FROM silver.dim_policy_bitemporal
WHERE policy_id = :policy_id
  AND :as_of_valid     >= valid_from_utc    AND :as_of_valid     < COALESCE(valid_to_utc,    TIMESTAMP '9999-12-31 00:00:00 UTC')
  AND :as_of_knowledge >= recorded_from_utc AND :as_of_knowledge < COALESCE(recorded_to_utc, TIMESTAMP '9999-12-31 00:00:00 UTC');
```

- **Lossy Denormalization:** Never collapse `M:N` bridge tables into comma-separated strings or un-aggregated joins; verify functional dependencies so updating one dimension attribute cannot leave half-updated copies.

## 3. NoSQL / Semi-Structured Document Traps (`Berkeley Data 101`)

- **Embedding vs Referencing:** Embed sub-documents ONLY when the child set is **strictly bounded** (e.g., `1–20` line items on an order) and always read together. **Unbounded array growth** (appending user activity logs or comments into 1 document) triggers document relocation, write amplification, and crashes the `16 MB` MongoDB doc cap / Postgres TOAST threshold.
- **Schema-on-Read Drift:** Missing fields, mixed types (`"100"` vs `100`), and renamed nested keys pass ingestion silently and break downstream aggregations. Enforce JSON Schema validation at write boundaries or cast explicitly in Silver with DLQ fallback.

## 4. Vector, Spatial & Graph / Entity-Resolution Edges (`Berkeley CS186`, `CS224W`, `Data 101`)

- **Vector ANN Pre-Filter vs Post-Filter Cliff:** Approximate Nearest Neighbor indexes (**HNSW / IVF**) ignore SQL `WHERE` predicates during graph traversal when **post-filtering** is used: requesting `LIMIT 10` with `WHERE tenant_id = 'rare_corp'` (1% selectivity) often returns **0–2 rows** instead of 10! Enforce **iterative/pre-filtered ANN** (e.g., `pgvector >= 0.8` iterative scan) or partition indexes by tenant, and measure **Recall@K vs exact scan** on filtered slices:

```sql
-- pgvector 0.8+: enable iterative scan so filtered ANN still returns full top-K
SET LOCAL hnsw.iterative_scan = relaxed_order;
SET LOCAL hnsw.max_scan_tuples = 20000;

SELECT chunk_id, 1 - (embedding <=> :query_vec) AS cosine_sim
FROM rag.chunks
WHERE tenant_id = :tenant_id AND acl_scope = 'internal'
ORDER BY embedding <=> :query_vec
LIMIT 10;
```

- **Spatial Indexing Boundary Traps:** R-Trees, Geohash, and **H3** discrete grids split nearby points across cell borders. Never query only the point's own H3 cell — expand to the **k-ring neighborhood** (`gridDisk(origin_cell, k)`) first, then filter by exact great-circle / Haversine distance (`ST_DWithin`).
- **Entity Resolution (Cross-Source Deduplication):** Exact $O(N^2)$ pairwise matching collapses past ~50k entities — use **blocking keys** (normalized zip/domain/prefix or **MinHash/LSH**). Treat **false merges** as far more destructive than false splits: always store a reversible `entity_link(source_id, canonical_id, score, rule_version)` table and guard against **transitive closure snowballing** (where `A≈B` and `B≈C` wrongly merges `A=C`).
- **Graph Modeling:** Keep 1–2 hop lookups in relational tables (`edges(src_id, dst_id, rel_type, valid_from)`); graduate to a Property Graph / Graph engine (`Neo4j` / `DuckPGQ`) only when variable-length traversals (`3+` hops), shortest-path, or community/GNN features dominate.
