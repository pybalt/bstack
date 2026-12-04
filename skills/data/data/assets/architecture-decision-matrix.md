# Data Architecture & Storage Decision Matrix (ADR-Ready)

## 1. 5-Axis Access-Pattern Profile
- **Data Volume & Growth:** Current `<X GB>` · Ingest rate `<Y GB/day or events/sec>` · 24-month projection `<Z TB>`
- **Read / Write Ratio & Latency SLA:** `<e.g., 85% reads / 15% writes · point lookups < 20ms · dashboards < 3s>`
- **Dominant Access Patterns:** `<PK lookup | time-range scan | wide analytical GROUP BY | full-text | vector ANN | graph>`
- **Mutation Profile:** `<append-only immutable | frequent random UPDATE/DELETE | retro-dated bitemporal corrections>`
- **Consistency & Governance:** `<strict ACID | read-your-own-writes | eventual>` · Sensitivity: `<public | internal | PII | PHI>`

## 2. Candidate Storage / Engine Trade-Off Comparison
| Option | Physical Layout | Wins On | Hurts On / Edge Risks | Operational & Sync Tax |
| :--- | :--- | :--- | :--- | :--- |
| **Option A (Recommended):** `<e.g., PostgreSQL + DuckDB/Parquet>` | Row (B-Tree) + Columnar | Simplicity, ACID, zero dual-write | OLTP/OLAP contention past ~500 GB | Low (1 transactional DB) |
| **Option B:** `<e.g., BigQuery / ClickHouse>` | Columnar (PAX / MergeTree) | Sub-second multi-TB scans, 10× compression | Single-row updates, CDC sync lag | Medium (CDC pipeline required) |
| **Option C:** `<e.g., Iceberg Lakehouse>` | Columnar Parquet + Metadata | Open format, zero lock-in, Spark/Trino/DuckDB | Compaction & snapshot expiry ops | High (catalog + compaction jobs) |

## 3. Selected Architecture & Throughput Levers
- **Decision:** `<Chosen stack & storage layout>`
- **Key Physical Layout Choices:**
  - **Primary / Partition Key:** `<e.g., UUIDv7 / DATE(event_at_utc) — avoids B-tree splits & hot-spotting>`
  - **Sort / Cluster Order:** `<e.g., (tenant_id, event_at_utc) — maximizes zone-map pruning & RLE compression>`
  - **Write Throughput Levers:** `<bulk COPY / batching / connection pooling / deferred secondary indexes>`
  - **Read / Transfer Levers:** `<covering INCLUDE index / pre-aggregated Gold OBT / Arrow-ConnectorX / cache lease>`

## 4. Zero-Debt Evolution & Migration Thresholds
- **Stay on current choice while:** `<e.g., table < 500 GB AND p95 analytical query < 3s AND write rate < 5k/s>`
- **Trigger to graduate to next tier:** `<exact measured threshold that justifies adding a dedicated OLAP/LSM/Vector store>`
- **Knowledge Persistence:** Save this decision in `docs/adr/` / Architecture Board / Engram.
