# 06 — Testing, Contract Verification, Profiling & Tail Latency

> Pragmatic backend verification: real dependencies via Testcontainers, automated OpenAPI breaking-change and fuzz gates, N+1 query ceilings, low-overhead live profilers, and tail-latency math. Cross-link `odd-build` for vertical slicing, `systematic-debugging` for repro-first triage, and `qa-verify` for final frozen-fingerprint RDD receipts.

---

## 1. Testcontainers Over SQLite Stand-Ins

**Ban SQLite in-memory stand-ins for PostgreSQL services.** SQLite silently hides production-fatal divergences:
- Zero row-level / `ACCESS EXCLUSIVE` / `FOR UPDATE SKIP LOCKED` lock semantics.
- Different MVCC isolation behavior (no PostgreSQL SSI `40001` testing).
- Missing or incompatible `JSONB` operators, partial indexes (`WHERE published_at IS NULL`), `TIMESTAMPTZ`, `UUID`, `ON CONFLICT` edge cases, and Row-Level Security (`RLS`).

Run integration suites against ephemeral real PostgreSQL and Redis containers via **Testcontainers**, applying the **exact production migration scripts** at suite boot (also validating migration syntax automatically).

```python
# pytest + testcontainers-python with SQLAlchemy N+1 query counter
import pytest
from sqlalchemy import create_engine, event
from testcontainers.postgres import PostgresContainer

@pytest.fixture(scope="session")
def pg_engine():
    with PostgresContainer("postgres:16-alpine") as pg:
        engine = create_engine(pg.get_connection_url())
        # apply real migrations here before yielding
        yield engine
        engine.dispose()

class QueryCounter:
    def __init__(self, engine):
        self.engine, self.count = engine, 0
    def _listener(self, conn, cursor, statement, params, context, executemany):
        self.count += 1
    def __enter__(self):
        event.listen(self.engine, "before_cursor_execute", self._listener)
        return self
    def __exit__(self, *args):
        event.remove(self.engine, "before_cursor_execute", self._listener)
```

```typescript
// Vitest + @testcontainers/postgresql session harness
import { PostgreSqlContainer } from '@testcontainers/postgresql';
import { Pool } from 'pg';

const container = await new PostgreSqlContainer('postgres:16-alpine').start();
const pool = new Pool({ connectionString: container.getConnectionUri() });
// Run real SQL migrations, execute behavioral tests, tear down pool & container
```

---

## 2. Contract Gates: `openapi_contract_lint.py`, `oasdiff` & Schemathesis

Static review alone misses subtle schema drift and backwards-incompatible removals. Enforce automated gates in CI:

1. **Static Spec & Breaking-Change Lint (`scripts/openapi_contract_lint.py`):**
   ```bash
   python3 scripts/openapi_contract_lint.py openapi.yaml --baseline main-openapi.yaml --strict
   ```
   Blocks legacy `nullable` (`true`/`false`), missing RFC 9457 error responses, missing `Idempotency-Key` on critical `POST`s, broken `$ref`s, and breaking diffs (`OAS009`).
2. **`oasdiff` Breaking-Change CI Gate:**
   ```bash
   oasdiff breaking main-openapi.yaml pr-openapi.yaml --fail-on ERR
   ```
   Catches deep OpenAPI composition breaks (`oneOf`/`anyOf`, header/status changes, required response changes).
3. **`Schemathesis` Stateful Property-Based Fuzzing:**
   ```bash
   schemathesis run openapi.yaml --url http://127.0.0.1:8000 --checks all
   ```
   Automatically generates boundary payloads, malformed types, and stateful request chains (`POST -> GET -> PATCH -> DELETE`) to uncover unhandled `500 Internal Server Error` crashes and response schema drift.
4. **Consumer-Driven Contracts (`Pact`):** For multi-team internal service boundaries where consumers depend on narrow response projections, verify provider builds against published consumer pacts.

---

## 3. N+1 Query Ceilings & Execution Plan Verification

ORM lazy loading turns single-page endpoints into $O(N)$ roundtrip storms invisible on 2-row local seed data.

- **Hard Query-Count Invariant:** Assert `query_count <= C` across **two fixture cardinalities** (e.g., `N = 5` and `N = 50` rows). If query count grows with `N`, an N+1 loop exists — fix via eager joins (`selectinload` / `joinedload`), batch `WHERE id = ANY($1)`, or request-scoped DataLoader.
- **Hot Query Plan Proof:** Validate every new list/filter query against representative data volume using:
  ```sql
  EXPLAIN (ANALYZE, BUFFERS)
  SELECT id, created_at, amount_cents
  FROM orders
  WHERE tenant_id = '...'
  ORDER BY created_at DESC, id DESC
  LIMIT 51;
  ```
  Inspect for: unexpected `Seq Scan` on large tables, high `shared read` buffer misses, `Sort Method: external merge Disk` spills, or inflated `Rows Removed by Filter`.
- **DB-Generated Config Cardinality Guard:** Whenever a query compiles a database table into an edge/proxy configuration or feature bundle, assert hard **row-count and byte-size ceilings** before publishing and fail safe to the last known-good snapshot instead of panicking workers.

---

## 4. Tail Latency Multiplication & Live Profiling

### Tail Latency Math (Why Averages Lie)
Always track **`p95`**, **`p99`**, and **`p99.9`** — an average of `60 ms` routinely masks `500 ms` `p99` tail spikes.
- **Sequential Hop Addition:** $k$ chained remote calls of `100 ms` each yield $100k\text{ ms}$ baseline (`10 hops = 1,000 ms`) before queueing variance.
- **Parallel Fan-Out Amplification:** If a request fans out to $N$ independent backend shards/services, each with a $1\%$ probability of slow tail response (`p99`), the probability that the overall response experiences a slow tail is:
  $$P(\ge 1 \text{ slow}) = 1 - (1 - 0.01)^N$$
  - $N = 10 \Rightarrow 9.6\%$ slow requests.
  - $N = 100 \Rightarrow \mathbf{63.4\%}$ slow requests!
  Mitigate via hedged safe reads (see `references/04-resilience-backpressure-and-transport.md`), request coalescing, and eliminating unnecessary fan-out hops.

### Low-Overhead Profiling Tooling
Profile real staging/canary traffic under load before guessing optimizations:

| Runtime | Primary Profiler | Key Bottlenecks Caught |
| :--- | :--- | :--- |
| **Python** | **`py-spy`** (`py-spy record -o flame.svg --pid <PID>`) | GIL contention, sync I/O blocking async loop, hot serialization/Pydantic loops — zero restart required |
| **Node.js / TS** | **`Clinic.js`** (`clinic doctor`, `bubbleprof`, `flame`) | **Event-loop lag (`> 50 ms` warning)**, synchronous JSON/crypto stalls, async promise chains, GC pressure |
| **Go / Rust / JVM / Polyglot** | **`pprof`** (`go tool pprof -http=:8080`) / continuous **Pyroscope** | Heap allocation churn, lock/mutex contention (`block`/`mutex` profiles), goroutine leaks, CPU flamegraphs |
