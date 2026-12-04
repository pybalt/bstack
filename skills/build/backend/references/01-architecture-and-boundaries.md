# 01 — Architecture, Service Boundaries, Sagas, Outbox & Caches

> Grounded laws for service granularity, distributed workflows, cache consistency math, bandwidth budgets, and executable architectural governance. Cross-link to `ship-ops` for multi-release deployment choreography and `data` for OLAP/lakehouse separation.

---

## 1. Modular Monolith vs. Microservices (Granularity Decision Rule)

Default to a **Modular Monolith** with strict in-process module interfaces and logically separated schemas. Split into separate deployable services **only** when measured **Disintegrators** outweigh **Integrators**.

| Force Class | Concrete Signals | Architectural Implication |
| :--- | :--- | :--- |
| **Integrators** (keep together) | Cross-entity ACID transactions, chatty multi-hop RPCs, shared mutable domain state, coupled release cadence, tight fault coupling | Consolidate in a Modular Monolith; splitting degrades fault tolerance and multiplies network/security latency |
| **Disintegrators** (justify split) | Independent deployment velocity, starkly different scaling/elasticity profiles, strict security/compliance isolation, distinct SLA tiers | Extract a bounded service with dedicated data ownership and explicit async/RPC contract |

**When to avoid a Modular Monolith:**
- **Extreme operational characteristics:** If individual workflows require independent elasticity, fault tolerance, availability, or horizontal scaling that a single deployment unit cannot satisfy, choose a distributed style.
- **Frequent technical-layer swaps:** If expected churn is predominantly horizontal technology replacement (e.g., swapping UI or persistence frameworks across all domains) rather than domain-aligned feature delivery, a clean layered architecture minimizes cross-module churn.

**Database Topology & SLA Isolation:**
- A **monolithic database topology** becomes a synchronization bottleneck when domains cannot be cleanly partitioned; move to a **domain-based database topology** to bound lock contention, schema coupling, and sync windows.
- **Isolate disparate availability SLAs into separate databases** and annotate target SLAs explicitly on architecture diagrams. Express availability targets in concrete downtime seconds to prevent ambiguity:

| Availability Tier (`365.25 d = 31,557,600 s`) | Downtime / Year | Practical Operational Meaning |
| :--- | :--- | :--- |
| `99.90%` (three nines) | `8.77 hours` (`31,558 s`) | Survives planned maintenance windows |
| `99.99%` (four nines) | `52.60 minutes` (`3,156 s`) | Requires automated failover and zero-downtime DDL |
| `99.999%` (five nines) | `5 min 16 sec` (`316 s`) | Demands active-active multi-zone isolation and sub-second automated recovery (`~1 s` detection targets) |

---

## 2. Latency Physics & Bandwidth Budgets (Stamp Coupling)

- **Chained call multiplication:** Each added cross-service hop compounds serialization, TLS/auth verification, network transit, and secondary DB lookups (turning a `30 ms` local query into `300–400 ms`, or ten sequential `100 ms` hops into `1,000 ms` baseline before tail variance). Measure `p95` and `p99` (`60 ms` average routinely masks `500 ms` `p99`).
- **Protocol trade-off for shared services:** When inter-service data retrieval is unavoidable, prefer binary RPC (**gRPC**) or asynchronous event replication over verbose synchronous JSON/HTTP chains to cut serialization and security handshake overhead.
- **Bandwidth is finite — eliminate Stamp Coupling:** Passing whole domain aggregates when a consumer needs three fields saturates links rapidly:
  - **Math:** `500 KB` payload × `2,000 req/s` = `1,000,000 KB/s` (`~1 GB/s` = `8 Gbps` sustained on one route).
  - **Rule:** Enforce narrow, purpose-built DTOs/projections per consumer contract; never broadcast bloated canonical records over high-QPS endpoints or event topics.

---

## 3. Distributed Transaction & Saga Taxonomy

Cross-service all-or-nothing transactions are fragile under partial failure. Exhaust local ACID transactions first; when distributed state mutation is unavoidable, select strictly from the valid Saga quadrant (`[Sync|Async] × [Atomic|Eventual] × [Orchestrated|Choreographed]`):

| Pattern | Coordinates | Consistency | Communication | Verdict & Operational Law |
| :--- | :--- | :--- | :--- | :--- |
| **Epic (SAO)** | Orchestrated | Atomic | Sync | Viable only for low-throughput, tightly bounded workflows; high latency + orchestrator bottleneck |
| **Parallel (AEO)** | Orchestrated | Eventual | Async | **Preferred orchestrated Saga.** Explicit state machine + compensating transactions + idempotent steps + orchestrator retries for brief outages; deploy redundant orchestrator instances to eliminate SPOF |
| **Anthology (AEC)** | Choreographed | Eventual | Async | **Preferred high-scale Saga.** Highest parallelism and fault tolerance via decoupled event streams; requires strong correlation/observability and idempotent consumers |
| **Horror Story (AAC)** | Choreographed | Atomic | Async | **BANNED.** Impossible to coordinate atomic rollback asynchronously without a mediator -> permanent split-brain |
| **Fantasy Fiction (AAO)** | Orchestrated | Atomic | Async | **BANNED.** Illusory atomicity — async branches fail out-of-order while earlier commits are already visible to readers |

---

## 4. Transactional Outbox Pattern (`FOR UPDATE SKIP LOCKED`)

Never execute `DB COMMIT` followed by a separate `broker.publish()` call (**dual-write bug** — a process crash or network blip between calls permanently drops events or publishes uncommitted ghost events).

### Invariant
Write domain state **and** the outgoing event row to `outbox_events` inside the **exact same ACID database transaction**, return `2xx` to the caller, and relay events asynchronously via CDC or a polling worker using `FOR UPDATE SKIP LOCKED`.

```sql
CREATE TABLE outbox_events (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    aggregate_id UUID        NOT NULL,
    event_type   TEXT        NOT NULL,
    payload      JSONB       NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    attempts     INT         NOT NULL DEFAULT 0,
    last_error   TEXT
);

-- Keep index tiny: covers ONLY unpublished rows
CREATE INDEX CONCURRENTLY IF NOT EXISTS idx_outbox_pending
    ON outbox_events (created_at)
    WHERE published_at IS NULL;
```

**Concurrent Relay Claim Query (Multi-Worker Safe):**
```sql
WITH claimed AS (
    SELECT id
    FROM outbox_events
    WHERE published_at IS NULL
      AND attempts < 10
    ORDER BY created_at
    FOR UPDATE SKIP LOCKED
    LIMIT 100
)
UPDATE outbox_events o
SET attempts = o.attempts + 1
FROM claimed
WHERE o.id = claimed.id
RETURNING o.id, o.aggregate_id, o.event_type, o.payload;
```
- **Delivery guarantee:** At-least-once. Every downstream consumer MUST deduplicate using `event_id` (see `references/02-api-contracts-and-idempotency.md`).
- **DLQ & Cleanup:** Alert and quarantine rows hitting `attempts >= 10`; partition or periodically prune `published_at IS NOT NULL` rows older than retention window to prevent table bloat.

---

## 5. Cache Topologies & Replication Collision Math

Select cache topology from **working-set size** and **mutation frequency**, not habit:

| Dimension | Replicated (In-Process / Near) Cache | Distributed (External Cluster) Cache |
| :--- | :--- | :--- |
| **Working-Set Size** | **`< 100 MB`** per node | **`>= 100 MB`** (or unbounded growth) |
| **Update Profile** | Low update frequency (reference data, feature flags, pricing tiers) | High mutation frequency or strict consistency (inventory counts, rate-limit counters, sessions) |
| **Strengths** | Nanosecond local reads, high fault tolerance if peer dies | Single authoritative copy per key, strong consistency across nodes |
| **Hazard** | Stale reads & write collisions during replication lag (`RL`) | Network hop latency + cluster failover availability dependency |

### Data Collision Rate Formula (Replicated Cache Viability)
Before choosing a replicated cache, compute minimum, normal, and **peak** collision probability using update rate $U$ (updates/sec), replication latency $RL$ (seconds), and total cache entries $S$ (assuming uniform key distribution; hot-key skew multiplies collisions further):

$$\text{Collisions/hour} \approx U_{\text{hr}} \times \left(\frac{U_{\text{sec}} \times RL}{S}\right)$$

**Reference Benchmarks at `72,000 updates/hour` (`20 updates/sec`) across `S = 10,000` entries:**
- At `RL = 100 ms` (`0.1 s`): $72,000 \times (20 \times 0.1 / 10,000) =$ **`14.4 collisions/hour` (`0.02%`)** — viable only if domain tolerates rare stale/conflict resolution.
- At `RL = 1 ms` (`0.001 s`): $72,000 \times (20 \times 0.001 / 10,000) =$ **`0.14 collisions/hour` (`0.0002%`)** — two orders of magnitude lower collision risk.
- At peak burst spikes (e.g., `RL` degrades or update rate jumps 5×): collision rate climbs to **`72.0 collisions/hour` (`0.1%`)** or higher. Always size against **peak update rate** and hot-key skew, never hourly averages.
- **Sync Observability:** Attach `(request_id, timestamp)` to cache-sync and DB-replication streams to measure live replication latency continuously.

---

## 6. Event-Driven Hazards: Poison Loops & Backpressure

- **Poison Event Loop Prevention:** When Service A emits event `X`, triggering Service B to emit derived event `Y`, which Service A consumes to re-emit `X`, the cluster enters an infinite amplification loop.
  - **Fix:** Propagate `correlation_id`, `causation_id`, and `origin_service` headers on every event; enforce a hard `hop_count` ceiling; deduplicate no-op state transitions (ignore duplicate inputs matching prior committed state).
- **Consumer Speed Mismatch (Backpressure Queues):** Whenever a high-throughput stream ingestion service feeds a slower DB-backed persistence consumer, decouple them with a **dedicated durable queue** so the slower consumer pulls at its own sustainable rate without stalling ingestion.
- **Broker High Availability:** Single-node message brokers are fatal single points of failure; run clustered quorum queues/brokers across failure domains before moving business-critical state to async flows.

---

## 7. Executable Fitness Functions & ADR Governance

Codify structural invariants as **automated CI/runtime fitness functions** rather than prose guidelines:
- **Operational checks:** Per-instance memory ceilings, live replication sync-time telemetry (`request_id, timestamp`), and scheduled fault/latency injection verifying graceful degradation.
- **Boundary checks:** Automated CI gates enforcing RFC 9457 error schemas (`openapi_contract_lint.py`), zero cyclic module imports, and strict DTO projection bounds.
- **Decision record:** Log major boundary trade-offs, workload math, weighted criteria, and measurable revisit triggers in `assets/adr-template.md`.
