# 03 — PostgreSQL 11–18 Zero-Downtime Migrations, Concurrency & Pooling

> Authoritative OLTP database engineering rules: FIFO lock queues, non-blocking DDL (`PG001`–`PG010`), MVCC write skew, distributed quorum traps, logical major upgrades, and PgBouncer transaction pooling. Lint every migration with `scripts/migration_lock_lint.py` and start from `assets/migration-expand-contract.sql`. Cross-link `ship-ops` for multi-release canary/pod sequencing and `data` for OLAP/lakehouse/ETL workloads.

---

## 1. PostgreSQL FIFO Lock Queue Physics

PostgreSQL grants locks in **strict FIFO queue order**. A millisecond `ALTER TABLE` requesting `ACCESS EXCLUSIVE` that waits behind a 20-second `SELECT` (`ACCESS SHARE`) immediately **blocks every subsequent `SELECT`, `INSERT`, `UPDATE`, and `DELETE`** arriving behind it in the queue -> total connection pool exhaustion in seconds.

### Mandatory Guardrails
1. **Bounded Lock & Statement Timeouts on Every DDL:** Wrap every migration transaction in:
   ```sql
   SET LOCAL lock_timeout = '2s';
   SET LOCAL statement_timeout = '30s';
   ```
   For non-transactional DDL (`CREATE INDEX CONCURRENTLY`), set session-level `SET lock_timeout = '2s';` before executing and retry with jittered backoff if lock acquisition times out.
2. **Global Zombie-Transaction Cap:** Configure `idle_in_transaction_session_timeout = '30s'` (or tighter) on OLTP roles so abandoned transactions cannot hold locks or block autovacuum indefinitely.
3. **Protect OLTP from Ad-Hoc Analytics:** Route expensive analytical scans and backups to read replicas or a dedicated analytical warehouse (see `data` skill) so long-running `ACCESS SHARE` locks never starve OLTP DDL or transactions.

---

## 2. PostgreSQL 11–18 Zero-Downtime DDL Matrix

| Operation | Lock Acquired | Blocks | Hazard / PG Version Nuance | Zero-Downtime Pattern |
| :--- | :--- | :--- | :--- | :--- |
| `CREATE [UNIQUE] INDEX` / `DROP INDEX` | `SHARE` / `ACCESS EXCLUSIVE` | Writes / All | Full scan blocks DML for minutes–hours | `CREATE [UNIQUE] INDEX CONCURRENTLY IF NOT EXISTS` (`SHARE UPDATE EXCLUSIVE`); **MUST run outside `BEGIN..COMMIT`** (e.g., Alembic `autocommit_block()`) |
| `ADD CONSTRAINT` (FK / `CHECK`) | `ACCESS EXCLUSIVE` / `SHARE ROW EXCLUSIVE` | All / Writes | Scans entire table while holding blocking lock | Tx 1: `ADD CONSTRAINT ... NOT VALID` (instant metadata). Tx 2: `VALIDATE CONSTRAINT ...` (`SHARE UPDATE EXCLUSIVE`, non-blocking) |
| `ADD CONSTRAINT ... UNIQUE` | `ACCESS EXCLUSIVE` | All | Builds index synchronously under exclusive lock | Step 1: `CREATE UNIQUE INDEX CONCURRENTLY idx_u ON t(c)`. Step 2: `ALTER TABLE t ADD CONSTRAINT uq_c UNIQUE USING INDEX idx_u` |
| `ALTER COLUMN ... SET NOT NULL` | `ACCESS EXCLUSIVE` | All | Pre-PG 18 full table scan under `ACCESS EXCLUSIVE` | **PG 12–17:** `ADD CONSTRAINT chk_c_nn CHECK (c IS NOT NULL) NOT VALID` -> separate txn `VALIDATE CONSTRAINT` -> `SET NOT NULL` (skips scan!) -> `DROP CONSTRAINT chk_c_nn`. **PG 18+:** native `ALTER TABLE t ADD CONSTRAINT t_c_nn NOT NULL c NOT VALID` -> separate txn `ALTER TABLE t VALIDATE CONSTRAINT t_c_nn` |
| `ADD COLUMN ... DEFAULT` | `ACCESS EXCLUSIVE` (brief) | All | **PG 11+:** constant default is instant metadata-only; **volatile defaults** (`gen_random_uuid()`, `uuid_generate_v4()`, `random()`, `clock_timestamp()`, `nextval()`), `SERIAL`/`BIGSERIAL`/`SMALLSERIAL`, and `GENERATED ... STORED` rewrite the entire table! | Constant default is safe with `lock_timeout`; for volatile/computed values: add nullable -> batched backfill -> `NOT NULL` trick |
| `ALTER COLUMN ... TYPE` | `ACCESS EXCLUSIVE` | All | Full table rewrite unless binary-coercible (`varchar(50)` -> `varchar(100)` or `text`) | **Expand-Contract:** add new column -> dual-write -> batched backfill -> switch reads -> drop old column |
| `DROP COLUMN` / `RENAME` | `ACCESS EXCLUSIVE` (brief) | All | Metadata-only in PG, **but crashes live/canary ORM pods still querying old column** | **2-Release Expand-Contract:** Release $N$ stops all reads & writes across all envs (incl. canary — see `ship-ops`); Release $N+1$ drops/renames with `-- bstack:expand-contract-verified` (or `-- ship-ops:contract-verified`) |
| `VACUUM FULL` / `CLUSTER` / `LOCK TABLE` | `ACCESS EXCLUSIVE` | All | Rewrites/locks entire table blocking all traffic | **BANNED** in online migrations; use `pg_repack` or online partitioning |
| `ALTER TYPE ... ADD VALUE` | Exclusive on enum | Enum updates | Cannot use new value in same txn; `DROP VALUE` impossible | Run outside txn; prefer lookup table or `TEXT + CHECK` over PG `ENUM` for mutable sets |

### Schema Type Hygiene
- **Ban `CHAR(n)`:** Pads trailing spaces and wastes bytes -> use `TEXT` (or `VARCHAR` + `CHECK (length(c) <= n)`).
- **Ban bare `TIMESTAMP`:** Drops timezone context -> always use `TIMESTAMPTZ`.
- **Ban `FLOAT`/`REAL` for money:** Binary rounding drift -> always use `NUMERIC(p, s)` or integer minor units (`BIGINT` cents).

### Linter Pragmas (`scripts/migration_lock_lint.py`)
Annotate reviewed, verified exceptions directly on or immediately above the target DDL statement:
- `-- bstack:expand-contract-verified` *(alias `-- ship-ops:contract-verified`)* — certifies Release $N$ eliminated all live/canary references before Release $N+1$ executes `DROP COLUMN`, `DROP TABLE`, or `RENAME` (`PG008`).
- `-- bstack:type-widening-verified` — certifies a binary-coercible `ALTER COLUMN ... TYPE` widening (`varchar(50)` -> `varchar(100)`/`text`) that performs no table rewrite (`PG007`).
- `-- bstack:not-null-check-validated` — certifies a validated `CHECK (col IS NOT NULL)` constraint already exists from an earlier migration file before `ALTER COLUMN ... SET NOT NULL` (`PG005`).
- `-- bstack:ignore PG00X[,PG00Y]` — scoped rule suppression bound strictly to the single statement ending on (or immediately following) the comment line.

---

## 3. MVCC, Snapshot Isolation & Write Skew

PostgreSQL `REPEATABLE READ` (as well as MySQL/InnoDB `REPEATABLE READ` and Oracle's `SERIALIZABLE`) implements **Snapshot Isolation**. It prevents dirty reads, non-repeatable reads, and automatically detects single-row lost updates — **but it does NOT prevent Write Skew across multiple rows or tables**.

### The Write Skew Trap
Two concurrent transactions read overlapping state (e.g., *"at least 1 on-call doctor must remain active"*, or *"sum of debit holds <= account balance"*), each modifies a **disjoint** row, and both commit cleanly under `REPEATABLE READ`, violating the multi-row invariant.
- Atomic single-object operations do not prevent multi-object write skew.
- Database constraints spanning multiple rows cannot enforce write skew cleanly without fragile triggers or materialized views.

### Deterministic Fixes
1. **`ISOLATION LEVEL SERIALIZABLE` (PG SSI):** True serializable isolation aborts conflicting cycles with SQLSTATE `40001` (`serialization_failure`). Wrap the transaction in a bounded retry loop (`<= 3` retries with jitter).
2. **Explicit Row Locking (`SELECT ... FOR UPDATE`):** Lock all rows participating in the read set (or lock a single parent **conflict anchor** row, e.g., `SELECT id FROM accounts WHERE id = $1 FOR UPDATE`) when the row set is known upfront.
3. **Actual Serial Execution:** For ultra-hot single-partition invariants that fit within one core's throughput (e.g., ledger sequencers), route mutations through a single-threaded queue/actor or serialized stored procedure.

---

## 4. Distributed Replication, Quorums & Major Upgrades

### Leaderless Quorums & Linearizability Traps
- **Dynamo `w + r > n` is NOT linearizable by itself:** Even when write quorum $w$ and read quorum $r$ overlap ($w + r > n$), concurrent writes and stale replicas can return non-linearizable reads (violating read-after-write or monotonic reads) unless the database performs **synchronous read repair** and reads the latest state before returning.
- **Compare-and-Set requires consensus:** A linearizable compare-and-set (`CAS`) operation cannot be built safely on pure Dynamo leaderless quorums — it requires a consensus protocol (Raft/Paxos) or leader-coordinated lock.
- **Last-Write-Wins (LWW) drops concurrent writes:** Systems using LWW (e.g., Cassandra) silently discard concurrent writes to the same key under clock skew or concurrent updates. Avoid concurrent writers to the same key under LWW, or detect concurrent writes via version vectors and explicit application conflict resolution.
- **Linearizability Latency Cost:** Linearizable storage response time is fundamentally bounded below by network delay uncertainty. Prefer weaker consistency models paired with idempotency/compensating logic on latency-sensitive paths.

### Multi-Datacenter, Read Scaling & Durability
- **Multi-DC Quorum Math:** Total replica count `n` spans nodes across **all** datacenters; configure per-DC replica placement explicitly and use **asynchronous cross-DC replication** when synchronous cross-region RTT violates write latency SLOs.
- **Async Read Replicas:** Scale read-heavy workloads with async followers, but expect lag to jump from sub-second (normal) to **several seconds or minutes** during load spikes or network degradation. Monitor lag continuously and pin read-your-writes sessions to the primary.
- **Durability Boundary:** Confirm writes only after WAL flush to non-volatile storage and required replica acknowledgments (accepting that absolute durability is impossible if all disks and backups fail simultaneously).

### Zero-Downtime Major Version Upgrades
- **WAL Shipping Trap:** Physical WAL shipping tightly couples replication to the exact storage binary format — you **cannot** run different major database versions on leader and followers.
- **Logical Replication Pattern:** Decouple replication from storage layout using **logical replication** (row-level change stream; avoids non-determinism bugs present in statement-based replication). Provision followers on the target major version, catch up via logical replication, validate parity, and promote the upgraded follower with sub-second cutover.

---

## 5. Connection Pooling, PgBouncer & Transaction Hygiene

### Pool Sizing Formula
PostgreSQL forks an OS process per connection (`~5–10 MB` RAM each plus snapshot/context-switch contention). Over-provisioned app pools (`50 pods × 50 conns = 2,500 backends`) thrash CPU and hit `too many clients`.

$$\text{Active DB Connections} \approx (\text{DB cores} \times 2) + \text{effective spindles}$$

- **Example:** An 8-core SSD-backed primary reaches peak throughput around **`~17` active connections** (not 500).
- **Rule:** Ensure `(app_pods × maxPoolSize)` stays within DB connection budget. Once `pods × pool_size > ((DB_cores × 2) + spindles) × 2` or total client connections exceed `200`, place **PgBouncer (`pool_mode = transaction`)** in front of PostgreSQL.

### PgBouncer Transaction-Pooling Prepared Statement Trap
In `pool_mode = transaction`, consecutive transactions on one client socket land on different server backends, causing `prepared statement "S_1" already exists` or `does not exist` crashes unless configured properly:
- **PgBouncer `>= 1.21`:** Enable protocol-level prepared statement multiplexing by setting `max_prepared_statements > 0` (e.g., `200`) in `pgbouncer.ini`.
- **PgBouncer `< 1.21` or incompatible poolers:** Disable driver named prepared statements (`prepareThreshold=0` in JDBC, `QueryExecModeSimpleProtocol` in `pgx`, `statement_cache_size=0` in `asyncpg`).
- **Session State Ban:** Never rely on session-level `SET` variables, advisory session locks, or `LISTEN/NOTIFY` across transaction boundaries under `transaction` mode — always use `SET LOCAL` inside `BEGIN..COMMIT`.

```ini
# pgbouncer.ini — production transaction-pooling baseline
[pgbouncer]
pool_mode = transaction
max_client_conn = 2000
default_pool_size = 20
reserve_pool_size = 5
reserve_pool_timeout = 3
max_prepared_statements = 200
server_idle_timeout = 60
query_wait_timeout = 15
```

### Zero Network I/O Inside `BEGIN..COMMIT`
**Never** execute external HTTP calls, webhook pushes, payment gateway RPCs, or message-broker publishes inside an open database transaction. Holding a DB connection and row locks while waiting on a `2s–30s` network call exhausts the pool under minor downstream slowdown.
- **Fix:** Commit domain state + Transactional Outbox row in milliseconds, close the transaction, then execute network I/O asynchronously.
- **Pool Bulkheads:** Isolate web request DB pools from background worker/cron pools so slow batch jobs can never starve user-facing latency.
