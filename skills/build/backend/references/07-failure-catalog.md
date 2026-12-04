# 07 — Empirical Backend Failure Catalog (`be/*`)

> 20 high-frequency production failure modes distilled from field outages, formal RFCs, and PostgreSQL/distributed systems physics. Use for rapid incident triage and pre-PR design audits.

---

## Database & Migration Traps (`be/lock-*` .. `be/pgbouncer-*`)

### 1. `be/lock-queue-freeze`
- **Symptom:** Routine millisecond `ALTER TABLE` causes immediate site-wide latency spike and connection pool exhaustion.
- **Root Cause:** PostgreSQL grants locks in FIFO order; DDL waiting for `ACCESS EXCLUSIVE` behind a slow `SELECT` (`ACCESS SHARE`) blocks every subsequent `SELECT` behind it in the queue.
- **Deterministic Fix:** Prefix every DDL with `SET LOCAL lock_timeout = '2s'; SET LOCAL statement_timeout = '30s';` + retry loop; set `idle_in_transaction_session_timeout = '30s'`; route analytics to replicas.
- **Verification Gate:** `migration_lock_lint.py` (`PG001`) exits `0`.

### 2. `be/nonconcurrent-index`
- **Symptom:** Writes (or all queries on `DROP INDEX`) hang for minutes to hours during deployment.
- **Root Cause:** `CREATE INDEX` acquires `SHARE` (blocking DML) and `DROP INDEX` acquires `ACCESS EXCLUSIVE` for the full table scan.
- **Deterministic Fix:** Execute `CREATE [UNIQUE] INDEX CONCURRENTLY IF NOT EXISTS` / `DROP INDEX CONCURRENTLY IF EXISTS` outside any explicit `BEGIN..COMMIT` transaction block.
- **Verification Gate:** `migration_lock_lint.py` (`PG002`, `PG003`) exits `0`.

### 3. `be/unvalidated-constraint-lock`
- **Symptom:** Adding a foreign key, `CHECK`, `UNIQUE`, or `SET NOT NULL` freezes traffic on large tables.
- **Root Cause:** PostgreSQL scans every row while holding `ACCESS EXCLUSIVE` (or `SHARE ROW EXCLUSIVE`).
- **Deterministic Fix:** Use `ADD CONSTRAINT ... NOT VALID` + separate-txn `VALIDATE CONSTRAINT`; for `UNIQUE` build `CREATE UNIQUE INDEX CONCURRENTLY` + `ADD CONSTRAINT ... UNIQUE USING INDEX`; for `SET NOT NULL` use PG 12–17 `CHECK (c IS NOT NULL) NOT VALID -> separate-txn VALIDATE -> SET NOT NULL -> DROP CHECK` or PG 18+ `ALTER TABLE t ADD CONSTRAINT t_c_nn NOT NULL c NOT VALID -> separate-txn VALIDATE CONSTRAINT t_c_nn`.
- **Verification Gate:** `migration_lock_lint.py` (`PG005`, `PG006`, `PG010`) exits `0`.

### 4. `be/volatile-default-rewrite`
- **Symptom:** `ADD COLUMN ... DEFAULT` or `ALTER COLUMN ... TYPE` locks a multi-gigabyte table for tens of minutes and spikes disk I/O.
- **Root Cause:** Volatile defaults (`gen_random_uuid()`, `uuid_generate_v4()`, `random()`, `clock_timestamp()`, `nextval()`) and non-binary-coercible type changes force a full-table rewrite under `ACCESS EXCLUSIVE`.
- **Deterministic Fix:** Add nullable column -> batched backfill -> non-blocking `NOT NULL` pattern; use Expand-Contract (new column -> dual-write -> backfill -> cutover -> drop) for type changes.
- **Verification Gate:** `migration_lock_lint.py` (`PG004`, `PG007`) exits `0`.

### 5. `be/single-release-column-drop`
- **Symptom:** Deployment triggers immediate `500` error spike (`column "..." does not exist`) across API/worker/canary pods.
- **Root Cause:** `DROP COLUMN` or `RENAME` shipped in the same release as code changes while live/canary ORM pods still select the old schema.
- **Deterministic Fix:** Enforce 2-release Expand-Contract: Release $N$ stops reading/writing the column across **all** environments (including canaries — coordinate with `ship-ops`); Release $N+1$ executes `DROP COLUMN` with `-- bstack:expand-contract-verified`.
- **Verification Gate:** `migration_lock_lint.py` (`PG008`) exits `0` + verified zero live references before Release $N+1$.

### 6. `be/io-inside-db-tx`
- **Symptom:** Minor latency increase on a third-party API or webhook endpoint completely exhausts the PostgreSQL connection pool.
- **Root Cause:** Outbound HTTP/RPC/queue calls execute inside an open `BEGIN..COMMIT` transaction, pinning DB connections and row locks for seconds.
- **Deterministic Fix:** Move all external network I/O outside DB transactions; write domain state + Transactional Outbox row atomically and dispatch async; isolate web and worker DB pools (bulkheads).
- **Verification Gate:** Integration test verifying DB transaction closes before outbound HTTP mock/stub is invoked + `idle_in_transaction_session_timeout` alert.

### 7. `be/oversized-db-pool`
- **Symptom:** PostgreSQL CPU spikes to 100% under moderate traffic, memory balloons, or services throw `FATAL: sorry, too many clients already`.
- **Root Cause:** Unbounded pool multiplication (`50 pods × 50 maxPoolSize = 2,500` PG backends at `5–10 MB` RAM each + OS context-switch thrashing).
- **Deterministic Fix:** Size active DB connections to `(DB_cores × 2) + effective_spindles` (e.g., `~17` on 8-core SSD) and deploy PgBouncer in `pool_mode = transaction`.
- **Verification Gate:** Load test verifying `pg_stat_activity` active count stays bounded under `(cores × 2) + spindles` and `assets/resilience-checklist.md` passes.

### 8. `be/pgbouncer-prepared-collision`
- **Symptom:** Intermittent `ERROR: prepared statement "S_1" already exists` or `does not exist` after enabling PgBouncer.
- **Root Cause:** PgBouncer `pool_mode = transaction` reassigns server connections across transactions while client drivers assume session-scoped named prepared statements.
- **Deterministic Fix:** Set `max_prepared_statements > 0` (e.g., `200`) on PgBouncer `>= 1.21`, OR disable driver named prepared statements (`prepareThreshold=0` JDBC, `SimpleProtocol` pgx, `statement_cache_size=0` asyncpg).
- **Verification Gate:** Concurrent multi-request integration test routed through PgBouncer `transaction` mode completes with zero prepared-statement errors.

---

## Resilience, Overload & Transport Traps (`be/retry-*` .. `be/abrupt-*`)

### 9. `be/retry-amplification-storm`
- **Symptom:** A brief 5-second downstream slowdown escalates into a prolonged self-sustaining outage that persists even after the dependency recovers.
- **Root Cause:** Uncoordinated retries stacked across multiple layers (gateway × mesh × client SDK) multiply load by $3^k$ without a global cap.
- **Deterministic Fix:** Retry at **one layer only**, cap at `<= 3` attempts per request on transient errors/idempotent ops only, and enforce a `<= 10%` token-bucket retry budget.
- **Verification Gate:** Fault-injection test simulating 100% downstream `503`s confirms outbound request amplification never exceeds `1.10×`.

### 10. `be/unjittered-thundering-herd`
- **Symptom:** Downstream CPU and error rates oscillate in sharp periodic spikes every `2 s`, `4 s`, `8 s` during recovery.
- **Root Cause:** Pure exponential backoff without randomness causes thousands of failed callers to wake and retry in exact lockstep.
- **Deterministic Fix:** Apply AWS **Full Jitter**: `sleep = random(0, min(cap, base * 2^attempt))` (cap `10–30 s`), honoring `Retry-After` when `<= cap`.
- **Verification Gate:** Unit/simulation test confirming retry timestamps distribute uniformly across `[0, cap]` instead of clustering on powers of 2.

### 11. `be/unbounded-timeout-cascade`
- **Symptom:** Worker threads/event loops freeze indefinitely when a single downstream dependency stalls, or deep services waste CPU computing responses after callers already disconnected.
- **Root Cause:** Default infinite HTTP/DB timeouts or missing deadline propagation across service hops (or overly aggressive timeouts `< 2d + r` causing premature node death).
- **Deterministic Fix:** Enforce connect timeout (`1–3 s`), per-RPC timeout at `p99.9` (`>= 2d + r`), and propagate remaining caller deadline downstream (`child_timeout < parent_remaining_deadline`).
- **Verification Gate:** Fault-injection hang test (blackhole TCP socket) fails fast within configured timeout and aborts child calls once parent deadline expires.

### 12. `be/keepalive-alb-502`
- **Symptom:** Random, low-volume `502 Bad Gateway` errors under light/moderate load with AWS ALB logs showing `target_processing_time = -1`.
- **Root Cause:** App idle keep-alive timeout (`2–5 s` default in Node/Uvicorn/Gunicorn) closes a pooled TCP socket at the exact moment the `60 s` ALB dispatches a reused request onto it.
- **Deterministic Fix:** Set app `keepAliveTimeout > LB idle timeout` (`65 s` behind `60 s` ALB; in Node.js ALSO set `server.headersTimeout = 66_000`).
- **Verification Gate:** Startup config test asserting `keepAliveTimeout >= 65_000` and `headersTimeout > keepAliveTimeout` + soak test behind LB showing zero `target_processing_time = -1`.

### 13. `be/liveness-checks-db`
- **Symptom:** A 3-second database failover or Redis blip triggers simultaneous CrashLoopBackOff restarts across every application pod in the cluster.
- **Root Cause:** Kubernetes `livenessProbe` queries PostgreSQL/Redis, turning a transient dependency outage into mass container kills and cold-start thundering herds.
- **Deterministic Fix:** Keep `/health/live` (`livenessProbe`) strictly local-process-only; isolate dependency checks in `/health/ready` (`readinessProbe`) with tight timeouts.
- **Verification Gate:** Integration test pausing the Postgres Testcontainer confirms `/health/live` still returns `200 OK` while `/health/ready` returns `503`.

### 14. `be/abrupt-sigterm-drop`
- **Symptom:** Every rolling deploy produces a burst of client `502`/`504` connection-reset errors.
- **Root Cause:** Process exits immediately on `SIGTERM` (or lacks `preStop` delay), severing active keep-alive sockets before kube-proxy/ALB removes the pod IP.
- **Deterministic Fix:** Add `preStop: sleep 5–15s`, trap `SIGTERM` to stop accepting new sockets, drain in-flight requests (`15–30 s`), close DB/Redis pools cleanly, and set `terminationGracePeriodSeconds >= preStop + drain + 10s`.
- **Verification Gate:** Shutdown integration test sending `SIGTERM` mid-request verifies the in-flight request completes with `200 OK` and process exits `0`.

---

## Contract, Data Consistency, AuthZ & Testing Traps (`be/non-idempotent-*` .. `be/n-plus-one-*`)

### 15. `be/non-idempotent-post`
- **Symptom:** Mobile/flaky-network users experience duplicate charges, double orders, or duplicate provisioned resources after client retries.
- **Root Cause:** Non-idempotent `POST` endpoint executes side effects on every retry without deduplicating by client key and request fingerprint.
- **Deterministic Fix:** Require `Idempotency-Key` (UUIDv4) persisted atomically with SHA-256 request hash (`TTL >= 24 h`): return `409` if `in_progress`, `422` on payload hash mismatch, and replay stored response on `completed`.
- **Verification Gate:** `openapi_contract_lint.py` (`OAS004`) exits `0` + Testcontainers integration test verifying duplicate key replay, `409` race, and `422` payload mismatch.

### 16. `be/webhook-parsed-hmac-or-replay`
- **Symptom:** Valid provider webhooks fail signature verification randomly, expired webhooks can be replayed, or provider retries double-execute side effects.
- **Root Cause:** Computing HMAC over re-serialized parsed JSON (instead of raw bytes), non-constant-time `==`, missing `<= 300 s` timestamp skew check, or absent `UNIQUE(provider, event_id)` deduplication.
- **Deterministic Fix:** Capture raw bytes pre-JSON middleware, validate `abs(now - ts) <= 300s`, verify multi-key `v1,<sig>` with `hmac.compare_digest`/`timingSafeEqual`, insert `UNIQUE(provider, event_id)` before side effects, and return `2xx` fast (`< 3 s`).
- **Verification Gate:** Integration test verifying raw-byte signature pass, tampered body `401`, `> 300 s` timestamp `401`, rotated secondary key pass, and duplicate `webhook-id` no-op `200`.

### 17. `be/dual-write-no-outbox`
- **Symptom:** Downstream notifications, billing ledgers, or search indexes silently miss committed database records after pod crashes or broker restarts.
- **Root Cause:** Application commits to PostgreSQL and then calls `broker.publish()` separately (non-atomic dual-write).
- **Deterministic Fix:** Insert domain mutation + `outbox_events` row in the same DB transaction and relay asynchronously via CDC or `SELECT ... FOR UPDATE SKIP LOCKED`.
- **Verification Gate:** Integration test proving rollback drops both domain and outbox rows, while commit + simulated broker outage preserves outbox row for relay recovery.

### 18. `be/offset-pagination-drift`
- **Symptom:** Paginated feed endpoints grow progressively slower (`OFFSET 100000` takes seconds) and users see duplicated or missing records between pages.
- **Root Cause:** `LIMIT/OFFSET` scans and discards $O(N)$ rows while concurrent inserts shift row offsets mid-traversal.
- **Deterministic Fix:** Switch to AIP-158 opaque base64url `page_token` backed by composite keyset cursor `WHERE (created_at, id) < (:ts, :id)` and matching composite index.
- **Verification Gate:** `openapi_contract_lint.py` (`OAS005`) clean + Testcontainers pagination test verifying zero duplicates/skips when inserting rows concurrently between page fetches.

### 19. `be/jwt-alg-or-revocation-blindspot`
- **Symptom:** Forged tokens accepted via `alg: none`/HS256 confusion, SSRF via `jku`/`x5u`, SQLi via `kid`, or compromised sessions remain valid for 30 days after password reset.
- **Root Cause:** Unpinned JWT algorithm verification, unvalidated `kid`/`jku` headers, long-lived stateless JWTs without revocation, or missing refresh-token reuse detection.
- **Deterministic Fix:** Pin 1-key-1-alg (`EdDSA`/`ES256`/`PS256`; `RS256` legacy-compat only), sanitize `kid` (checking `isinstance(kid, str)`), block arbitrary `jku`/`x5u`, enforce `5–15 m` TTL + refresh rotation with family reuse revocation + DPoP nonces (or opaque Redis sessions for browser SaaS).
- **Verification Gate:** Auth test suite rejecting `alg: none`, wrong `typ`, malicious `kid`, stale rotated refresh token (confirming whole-family revocation), and missing `state`/PKCE.

### 20. `be/n-plus-one-and-sqlite-mock`
- **Symptom:** Endpoints pass unit tests in milliseconds on SQLite, then collapse in production with hundreds of queries per request or PostgreSQL lock/JSONB runtime errors.
- **Root Cause:** ORM lazy loading inside loops plus testing against SQLite/mocks instead of real PostgreSQL.
- **Deterministic Fix:** Eager-load associations (`joinedload`/`selectinload`/batch `ANY($1)`) and run integration suites on **Testcontainers** PostgreSQL with automated query-count ceilings (`N=5` vs `N=50`) and `EXPLAIN (ANALYZE, BUFFERS)`.
- **Verification Gate:** Testcontainers integration test asserting identical constant query count (`query_count <= C`) for 5-item and 50-item fixtures.
