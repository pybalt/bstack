# Data Architecture, Database Selection & Throughput Optimization

Use this guide when the user says *"I have this data — where should I put it, which DB/engine fits, columnar vs row, what are the trade-offs, and how do we maximize throughput?"*

## 1. The 5-Axis Access-Pattern Triage (Ask / Infer Before Picking Tech)

Never choose a database by buzzword. Characterize the workload across 5 concrete axes first (capture in `assets/architecture-decision-matrix.md`):
1. **Volume & Growth:** Current size + daily/monthly ingest rate (`< 50 GB`, `50 GB–5 TB`, `> 5 TB`).
2. **Read / Write Ratio & Latency SLA:** Point lookups `< 10 ms`, high-rate event writes (`10k–1M/s`), or multi-million-row aggregations (`1–30 s`).
3. **Dominant Access Pattern:** Lookup by PK (`id = ?`), time/range scan, wide multi-column `GROUP BY`, full-text search, vector ANN similarity, or multi-hop graph traversal.
4. **Mutation Profile:** Append-only immutable events vs frequent random `UPDATE`/`DELETE` in place.
5. **Consistency & Durability:** Strict ACID transactions (money/inventory) vs eventual/causal consistency (clicks/telemetry/cache).

## 2. Storage Engine Physics (Why Wrong Choices Collapse)

| Storage Engine / Layout | Physical Mechanic | Wins At | Breaks / Bleeds At |
| :--- | :--- | :--- | :--- |
| **Row-Store (NSM)** *(Postgres, MySQL, Oracle)* | All columns of 1 row sit contiguous on the same 8 KB page | Fast single-row `INSERT`/`UPDATE`, point lookups (`SELECT * WHERE id = ?`), strict ACID | Reading 3 columns out of 120 scans 97% useless bytes & thrashes CPU cache |
| **Column-Store (DSM / PAX)** *(BigQuery, Snowflake, DuckDB, ClickHouse, Parquet)* | Values of each column stored contiguously in compressed blocks/row-groups | Analytical scans (`SUM`/`GROUP BY`), 5–20× compression (RLE/dict/delta), SIMD vectorization | Single-row `UPDATE`/`DELETE` rewrites entire blocks/files (massive write amp) |
| **B-Tree Index / Storage** *(Postgres, InnoDB, Oracle)* | Balanced in-place mutable page tree | Predictable point + range reads, strong uniqueness & ACID locking | High-rate random writes (esp. **UUIDv4** causing 50% page splits & random I/O) + MVCC bloat |
| **LSM-Tree** *(RocksDB, Cassandra, Bigtable, ClickHouse MergeTree)* | Append-only MemTable + sorted immutable SSTables merged in background | Massive sequential write throughput, time-series / event ingest | Read amplification across levels (needs Bloom filters), background compaction CPU/I/O spikes, slow arbitrary updates |

## 3. Database & Storage Selector Matrix

| Workload Pattern | Default Best Choice | When to Graduate / Alternative |
| :--- | :--- | :--- |
| **Core transactional app + moderate analytics (`< 1 TB`)** | **PostgreSQL** (`JSONB`, declarative range partitions, `pg_trgm`, `pgvector`) | Graduate OLAP off Postgres to DuckDB/BigQuery/ClickHouse once analytical queries contend with OLTP I/O or exceed ~200–500 GB |
| **Local / CI / single-node analytics (`< 50–200 GB`)** | **DuckDB + Parquet** (or **Polars**) | Move to Cloud DW or Lakehouse once data needs multi-user concurrency, RBAC, or multi-TB scans |
| **Enterprise BI / Cloud Data Warehouse (`100 GB – 100+ TB`)** | **BigQuery** (serverless) or **Snowflake** | Use **Iceberg / Delta Lake** on S3/GCS when avoiding vendor lock-in or sharing tables across Spark, Trino, and DuckDB |
| **Real-time user-facing analytics / high-ingest logs & metrics** | **ClickHouse** or **TimescaleDB** (if already on Postgres) | ClickHouse wins at billions of rows + sub-second `GROUP BY`; avoid ClickHouse for frequent single-row `UPDATE`s |
| **High-write key/range store (`100k+ writes/s`, wide tables)** | **Bigtable / Cassandra / DynamoDB** (LSM / KV) | Requires designing row keys around exact query predicates upfront (ad-hoc joins are impossible) |
| **Flexible nested docs / catalogs** | **Postgres `JSONB`** first; **MongoDB** if massive horizontal sharding or doc-native ops | Never pick MongoDB if your core workload is multi-collection relational joins |
| **Sub-millisecond cache / rate limits / queues / sessions** | **Redis / Valkey** | Pair with durable DB; never use unpersisted cache as sole system of record |
| **Full-text / fuzzy / faceted search** | **Postgres `tsvector`/`pg_trgm`** (`< 10M` docs); **OpenSearch / Elasticsearch / Meilisearch** | Pay the CDC sync tax only when relevance scoring, analyzers, or faceting exceed Postgres |
| **Vector similarity / RAG (`< 1–5M` embeddings)** | **Postgres `pgvector` (HNSW)** | Dedicated vector DB (**Qdrant / Milvus**) only at tens of millions of vectors or strict low-latency filtered ANN |
| **Multi-hop graph traversals (`3+` hops)** | **Relational CTEs** for 1–2 hops; **Neo4j / DuckPGQ** for deep variable-length paths | Avoid adding a graph DB for simple `users -> orders -> items` joins |

> **The Single-Database Gravity Rule:** Every extra database introduces dual-write failure modes, CDC lag, schema sync bugs, and extra on-call burden. Default to **PostgreSQL** (transactional) + **Object Storage Parquet / Cloud DW** (analytical) until a concrete bottleneck justifies adding another store.

## 4. Throughput, Latency & Cost Optimization Playbook

### Write Throughput Levers
- **Batch ruthlessly:** Replace row-by-row `INSERT` loops with bulk `COPY`, multi-row `INSERT`, or Parquet file loads (**50–500× speedup** by amortizing network round-trips and WAL `fsync`).
- **Kill B-Tree page splits:** Never use random **UUIDv4** as a clustered/primary B-Tree key on high-write tables — use **UUIDv7 / ULID / monotonic sequence** so inserts stay sequential on the rightmost leaf.
- **Avoid hot-spotting on sharded/LSM stores (Bigtable/Cassandra/DynamoDB):** Never lead a distributed partition key with a raw monotonic timestamp or single hot tenant; prefix with high-cardinality hash/bucket (`tenant_bucket#ts`) so writes fan out across tablets/nodes.
- **Defer secondary indexes & pool connections:** During massive initial loads, drop non-unique secondary indexes and rebuild once; use connection pooling (**PgBouncer**) so 500 app workers don't thrash Postgres context switches.

### Read, Query & Transfer Throughput Levers
- **Sort physical data for zone-map pruning & compression:** On Parquet/Iceberg/ClickHouse/Snowflake, sort by `(low_cardinality_filter, time_bucket)` — unlocks **min/max row-group skipping** AND **RLE/dictionary compression** (`CMU 15-721` BtrBlocks physics).
- **Eliminate serialization bottlenecks:** Never pull 10M rows through row-by-row JDBC/ODBC cursors into Python — use **Arrow Flight / ConnectorX / Parquet export** (`10–50×` faster).
- **Keep execution vectorized:** Avoid row-by-row scalar UDFs in SQL/Spark (`Froid` principle: inline as SQL expressions or vectorized batches so SIMD & pushdown stay intact).
- **Protect caches from thundering herds (`MIT 6.5840` Memcached):** When a hot cache key expires, use **leases / single-flight request coalescing** + jittered TTLs so 1,000 concurrent requests don't stampede the database simultaneously.
- **Pre-aggregate & cover hot paths:** Use covering indexes (`INCLUDE (...)`) for OLTP hot reads and materialized rollups / Gold OBT tables for high-QPS BI dashboards.

## 5. Concrete Throughput Recipes & Sizing Thresholds

| Bottleneck | Naive Pattern (Slow / Fragile) | Production Fix | Typical Speedup |
| :--- | :--- | :--- | :---: |
| **Bulk OLTP load** | `for row in rows: cur.execute("INSERT ...")` | Postgres `COPY ... FROM STDIN` / batch multi-row `INSERT` (1k–10k rows/tx) | `50–500×` |
| **High-write PK index** | `id UUID DEFAULT gen_random_uuid()` (UUIDv4) | **UUIDv7** / ULID / `BIGINT GENERATED ALWAYS AS IDENTITY` | `3–10×` write IOPS, ~50% less B-Tree bloat |
| **Warehouse -> Python export** | `pd.read_sql()` over row-based JDBC/psycopg2 | `connectorx.read_sql()` / BigQuery Storage Read API (Arrow) / DuckDB Parquet | `10–50×` |
| **Connection storm** | 400 serverless workers opening direct Postgres connections | **PgBouncer** (`transaction` pooling mode) capping backend sockets to `2–4×` vCPU | Prevents RAM exhaustion & lock convoy |
| **Small-file Parquet lake** | Writing 50 KB files every 10 seconds to S3/GCS | Buffer micro-batches or compact into **128–512 MB** sorted Parquet files | `5–30×` query planning & scan speed |

```sql
-- PostgreSQL high-throughput pattern: monotonic key + covering hot-read index
CREATE TABLE events (
    event_id      BIGINT GENERATED ALWAYS AS IDENTITY,
    tenant_id     INT         NOT NULL,
    event_at_utc  TIMESTAMPTZ NOT NULL,
    status        TEXT        NOT NULL,
    amount_cents  BIGINT      NOT NULL,
    PRIMARY KEY (event_at_utc, event_id)
) PARTITION BY RANGE (event_at_utc);

-- Equality predicate first, range second, hot readout columns in INCLUDE (index-only scan)
CREATE INDEX idx_events_tenant_time_cov
    ON events (tenant_id, event_at_utc DESC)
    INCLUDE (status, amount_cents);
```

*(For big architectural choices between 2–3 competing stacks, pair with `visual-brief` to show the trade-off matrix before asking the user to decide.)*
