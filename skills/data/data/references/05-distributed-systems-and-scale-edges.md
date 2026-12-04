# Distributed Systems, Concurrency & Massive-Scale Data Edges

Distilled from real distributed data failures (`MIT 6.5840`, `CMU 15-440`, `CMU 15-721`, `Stanford CS244B`, `Stanford CS246`).

## 1. The "Exactly-Once" Myth & Split-Brain Protection

- **Networks duplicate, reorder, and delay packets:** True end-to-end "exactly-once" over an unreliable network does not exist — what exists is **at-least-once delivery + idempotent sink** (deduped by deterministic `idempotency_key` / `(offset, partition)` or atomic transaction).
- **Zombie Workers & Fencing Tokens (`MIT 6.5840` / `Raft` / `ZooKeeper`):** A worker holding a lock/lease can freeze (GC pause, VM stall) while a new leader takes over; when the frozen worker wakes up, it overwrites fresh data. Fix: attach a **monotonically increasing fencing token** (epoch/term) from the lock service and make the **storage layer reject any write with `token < last_seen_token`**.
- **Transactional Outbox Pattern:** Never do `COMMIT DB` followed by `kafka.produce()` as two separate non-atomic calls — a crash between them silently drops events forever. Write the event into an `outbox` table inside the same DB transaction and tail it via CDC or a relay worker.

```sql
-- Transactional Outbox + Fencing Token Guard (atomic commit, rejects stale zombie workers)
BEGIN;
    -- 1. Reject writes from a paused zombie worker carrying an older lease epoch
    UPDATE accounts
    SET balance_cents = balance_cents - :debit_cents,
        last_fence_token = :fence_token
    WHERE account_id = :account_id
      AND last_fence_token < :fence_token
      AND balance_cents >= :debit_cents;
    -- Application MUST assert rowcount == 1; abort otherwise!

    -- 2. Emit domain event inside the SAME ACID transaction (tailed by Debezium/relay)
    INSERT INTO outbox_events (event_id, aggregate_id, event_type, payload, created_at_utc)
    VALUES (:idempotency_key, :account_id, 'AccountDebited', :json_payload, NOW());
COMMIT;
```

## 2. Time, Clock Skew & Streaming Watermarks

- **Wall Clocks Lie (`CMU 15-440` / `Spanner`):** NTP adjustments jump wall clocks (`System.currentTimeMillis` / `NOW()`) forward AND backward across nodes. Never use wall-clock timestamps across machines to resolve write order ("Last-Write-Wins" silently drops newer writes on slightly slower clocks!); use **monotonic clocks** for durations and **logical clocks / sequence numbers / HLC** for ordering.
- **Event-Time vs Processing-Time:** Always aggregate streams by **event-time** (when the user acted), never processing-time (when the server received it) — otherwise outages or mobile offline bursts scramble historical windows.
- **Watermarks & Late Data:** Set an explicit watermark delay (`max_out_of_orderness`) + `allowed_lateness` window, and route events arriving past the watermark to a **late-data side output / DLQ** instead of silently dropping them.

## 3. Consistency & Database Isolation Anomalies (`CMU 15-445`, `CS186`, `CS244B`)

| Anomaly / Trap | How It Silently Breaks Data | Mitigation |
| :--- | :--- | :--- |
| **Stale Reads under Eventual Consistency** | User updates profile/balance on primary, immediately reads stale replica (violates read-your-own-writes) | Route read-after-write to leader/sync replica or track causal write token (`COPS` / session consistency) |
| **Snapshot Isolation Write Skew** | Two concurrent jobs/txns read the same snapshot, both pass an invariant check (e.g., "at least 1 on-call doctor" or "budget remaining >= $X"), and both commit violating the invariant | Use `SELECT ... FOR UPDATE`, materialize a shared conflict lock row, or elevate to `SERIALIZABLE` (SSI) |
| **2PC Coordinator Blocking** | Two-Phase Commit locks resources across shards indefinitely if the coordinator crashes after `PREPARE` | Prefer single-partition atomic writes, consensus-backed Raft/Paxos groups (`Spanner`), or compensating **Sagas** |
| **MVCC Vacuum / Undo Bloat** | A 2-hour analytical `SELECT` on an OLTP primary/hot-standby pins the oldest active snapshot, preventing Postgres `VACUUM` / Oracle Undo from reclaiming dead tuples and ballooning disk | Route long analytical queries to a dedicated replica (`hot_standby_feedback` carefully scoped) or columnar warehouse |

## 4. Massive-Scale Probabilistic Sketches (`Stanford CS246`, `Berkeley Data 101`)

When exact `COUNT(DISTINCT)`, `GROUP BY`, quantiles, or `N × N` comparisons exhaust memory or cluster cost, swap to bounded-error sketches (native in BigQuery `HLL_COUNT` / `APPROX_QUANTILES`, DuckDB, Postgres, Redis, Spark):

| Problem That Blows Up Exact Compute | Probabilistic Structure | Guarantee / Trade-Off |
| :--- | :--- | :--- |
| Exact `COUNT(DISTINCT user_id)` over billions of rows / sliding windows | **HyperLogLog (HLL)** | ~0.8–2% relative error in **~12 KB** RAM; **mergeable** across partitions/time rollups! |
| Top-K heavy hitters / frequency counts over unbounded streams | **Count-Min Sketch (CMS)** | Fixed sublinear memory; never underestimates (bounded overestimation error) |
| Fast negative membership pre-filter (avoiding disk/network lookups) | **Bloom / Cuckoo Filter** | Zero false negatives, tunable false-positive rate (1% ≈ 10 bits/item); Bloom cannot delete (use Cuckoo/Counting Bloom if deletes needed) |
| Near-duplicate detection / Entity Resolution on millions of docs/records | **MinHash + LSH** | Finds high-Jaccard/cosine pairs in ~$O(N)$ instead of $O(N^2)$ |
| Distributed streaming percentiles (`p50`, `p95`, `p99`) | **T-Digest / DDSketch** | Mergeable across workers with tight relative accuracy specifically at extreme tails (`p99`/`p99.9`) |
| Uniform random sample from an unknown-length stream | **Reservoir Sampling** | Exact uniform sample of size $k$ in single pass with $O(k)$ memory |

```sql
-- Mergeable HyperLogLog Rollup (BigQuery): compute daily sketches once, merge cleanly into WAU/MAU!
-- Step 1 (Daily Gold table): store compact ~12 KB sketch per day & segment
SELECT event_date, country, HLL_COUNT.INIT(user_id) AS user_hll_sketch
FROM silver.fct_events
GROUP BY 1, 2;

-- Step 2 (Exact-grain rollup to 28-day MAU without re-scanning raw events or double-counting!)
SELECT country, HLL_COUNT.MERGE(user_hll_sketch) AS approx_mau_28d
FROM gold.daily_user_sketches
WHERE event_date >= DATE_SUB(CURRENT_DATE(), INTERVAL 28 DAY)
GROUP BY 1;
```

## 5. Analytical Join & Execution Physics (`CMU 15-721`)

- **Hash Join Spill Cliff:** When the build side of a hash join exceeds worker RAM, spilling partitions to disk slows queries `5–20×`; filter and project the smaller build table BEFORE joining.
- **Cyclic / Multi-Way Joins (Graph Triangles / M:N Chains):** Pairwise binary joins can generate massive intermediate results before collapsing at the last join — check join order selectivity (or worst-case optimal / semi-join filtering) before running multi-hop analytical queries.
- **Keep Engines Vectorized (`Froid` / Arrow):** Non-inlined scalar UDFs break SIMD/LLVM compilation; row-by-row DB cursors choke network throughput — push logic into native SQL expressions and export bulk datasets via **Parquet / Arrow Flight / ConnectorX**.
