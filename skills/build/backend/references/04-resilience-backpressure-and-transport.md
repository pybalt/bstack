# 04 — Resilience, Backpressure, Rate Limiting & Transport Alignment

> Code-level resilience invariants: timeout budgets, single-layer Full-Jitter retry budgets, CoDel/Gradient2 adaptive concurrency, edge overload shedding, atomic Redis Lua rate limits, ALB keep-alive alignment, and container graceful shutdown. Pair with `assets/resilience-checklist.md`; cross-link `ship-ops` for K8s/ALB/HPA infrastructure manifests.

---

## 1. Timeout Budgets & Deadline Propagation

Never rely on client library defaults (many default to infinite timeouts). Every network hop requires explicit connect, per-RPC, and end-to-end deadline budgets.

### Timeout Floor & Cascading Premature Death
- **Ideal Floor:** Under bounded maximum one-way network delay $d$ and maximum handler execution time $r$:
  $$\text{timeout} \ge 2d + r$$
- **Too-Short Trap:** Setting timeouts aggressively below `p99.9` falsely declares slow-but-healthy nodes dead, triggering retries that add load and ignite cascading failures across the fleet.
- **Production Baseline:**
  - TCP/TLS connect timeout: **`1–3 s`**.
  - Per-RPC timeout: sized to **`p99.9`** of healthy downstream calls (typically **`200 ms – 5 s`**).
  - **Deadline Propagation:** Transmit remaining request deadline (e.g., gRPC `grpc-timeout` or HTTP deadline header) on every outbound call. Every child hop MUST clamp `child_timeout < parent_remaining_deadline` and abort immediately if remaining budget is `<= 0` (eliminates zombie work after callers already timed out).

---

## 2. Retries, AWS Full Jitter & 10% Retry Budgets

Unconstrained retries turn transient blips into self-sustaining outages.

### Five Non-Negotiable Retry Laws
1. **Retry at ONE Layer Only:** Never stack retries across API gateway × service mesh × application client × DB driver ($3^k$ amplification — 3 layers of 3 retries = `27×` traffic spike).
2. **Idempotent Operations Only:** Auto-retry ONLY safe/idempotent calls (`GET`, `PUT`, `DELETE`) or `POST` requests carrying an `Idempotency-Key`, and ONLY on transient failures (`429`, `502`, `503`, `504`, connect/read timeout, connection reset). Never retry `400`, `401`, `403`, `404`, `422`.
3. **Hard Attempt Cap:** **`<= 3` total attempts** per request.
4. **Global Retry Budget (`<= 10%`):** Gate retries behind a client-side token bucket (deposit `+0.1` tokens per successful request, deduct `1.0` token per retry, cap `max_tokens = 100`). When downstream is failing broadly, the bucket empties and stops retry amplification automatically.
5. **AWS Full Jitter:** Never use pure deterministic exponential backoff (`2s, 4s, 8s`), which wakes thousands of failed clients in synchronized waves:
   $$\text{sleep} = \text{random}\!\left(0,\; \min(\text{cap},\; \text{base} \times 2^{\text{attempt}})\right)$$
   Cap at `10–30 s` and honor `Retry-After` headers when present and `<= cap`.

```python
import random, time

class RetryBudget:
    def __init__(self, max_tokens: float = 100.0, deposit: float = 0.1, cost: float = 1.0):
        self.tokens, self.max_tokens, self.deposit, self.cost = max_tokens, max_tokens, deposit, cost
    def on_success(self) -> None:
        self.tokens = min(self.max_tokens, self.tokens + self.deposit)
    def allow_retry(self) -> bool:
        if self.tokens < self.cost:
            return False
        self.tokens -= self.cost
        return True

def full_jitter_sleep(attempt: int, base_s: float = 0.1, cap_s: float = 10.0, retry_after_s: float | None = None) -> None:
    delay = retry_after_s if (retry_after_s is not None and retry_after_s <= cap_s) else random.uniform(0, min(cap_s, base_s * (2 ** attempt)))
    time.sleep(delay)
```

### Hedged & Tied Reads (Tail Latency Mitigation)
In parallel fan-out of $N$ replicas where each has a $1\%$ slow tail (`p99`), the chance of hitting at least one slow replica is $1 - 0.99^{N}$ ($N=100 \Rightarrow 63\%$).
- **Rule:** Issue a second hedged read only after the first exceeds **`p95`**, strictly for **safe/idempotent reads**, under a **`<= 5–10%` hedge budget**, and cancel the losing in-flight request immediately when the first completes.

---

## 3. Circuit Breakers, Adaptive Concurrency & Edge Overload Shedding

### Circuit Breaker Baseline
- Sliding window (`count` or `time`), minimum **`10–20` calls** before evaluating.
- Trip `OPEN` at **`>= 50%`** failure rate or slow-call rate.
- Stay `OPEN` for **`15–60 s`** (return fast `503 Service Unavailable` + `Retry-After` or degraded cached fallback).
- Transition to `HALF-OPEN` permitting **`3–5` probe requests**; close only if probes succeed.

### Little's Law, CoDel & Adaptive Concurrency
By Little's Law ($L = \lambda W$), allowing unbounded in-flight concurrency $L$ under saturation inflates queue wait time $W$ nonlinearly until every request misses its deadline (**bufferbloat**).
- **Sojourn-Time Dropping (CoDel):** Drop queued work based on **queue sojourn time** (time spent waiting in queue) over a sliding window — not static giant FIFO depths.
- **Dynamic Concurrency Limits (Gradient2 / Vegas / AIMD):** Continuously measure `minRTT` (no-load latency) vs current `sampleRTT`; tighten the in-flight concurrency ceiling whenever RTT inflates (queueing onset) and probe upward slowly when latency matches `minRTT`. Prefer server-signaled credit/load feedback over blind client guesses.
- **Edge Overload Shedding (DAG Entry Control):** Reject excess traffic at the **service graph entry** (priority/price-aware token shedding + top-down SLO/deadline enforcement) rather than letting deep downstream microservices burn CPU on requests already doomed to time out upstream.
- **Blast-Radius Isolation:** Separate high-cost and critical endpoints into isolated worker pools (**bulkheads**), and partition multi-tenant traffic across **cells / shuffle shards** ($k$-of-$N$ nodes per tenant) so a single noisy tenant affects only a tiny fraction of peers.

---

## 4. Distributed Rate Limiting (Atomic Redis Lua)

- **Ban Fixed Window Counters:** A client sending full quota at `00:59` and again at `01:00` achieves a **`2×` boundary burst exploit**.
- **Algorithm Selection:**
  - **Token Bucket:** Best for interactive/public APIs requiring controlled short bursts.
  - **GCRA (Generic Cell Rate Algorithm):** Best for smooth pacing protecting downstream databases or third-party APIs — tracks a single Theoretical Arrival Time (`TAT`) key per entity with $O(1)$ memory.
  - **Sliding Window Counter:** Good low-memory approximate quota (2 bucket keys, weighted interpolation).
- **Atomicity & Headers:** Execute check-and-update inside a **single atomic Redis Lua script** (never `GET` then `SET` in application code — check-then-act fails under concurrency). On rejection, return **`429 Too Many Requests`** (`application/problem+json`), **`Retry-After`**, and IETF `RateLimit-Limit` / `RateLimit-Remaining` / `RateLimit-Reset`.

```lua
-- Atomic Redis Lua GCRA Rate Limiter
-- KEYS[1]: rate limit key | ARGV[1]: emission_interval_ms | ARGV[2]: burst_tolerance_ms | ARGV[3]: now_ms
local emission = tonumber(ARGV[1])
local burst = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local tat = tonumber(redis.call("GET", KEYS[1])) or now
if tat < now then tat = now end
local allow_at = tat - burst
if now < allow_at then
  local retry_after_ms = math.ceil(allow_at - now)
  return {0, 0, retry_after_ms}
end
local new_tat = tat + emission
local ttl_ms = math.ceil((new_tat - now) + burst + emission)
redis.call("PSETEX", KEYS[1], ttl_ms, new_tat)
local remaining = math.floor((burst + emission - (new_tat - now)) / emission)
return {1, math.max(0, remaining), 0}
```

---

## 5. HTTP Keep-Alive Alignment (Killing Ghost `502`s)

**The Race Condition:** Load balancers (AWS ALB default idle timeout = **`60 s`**) reuse persistent backend TCP connections. When application servers have shorter defaults (Node.js `5 s`, Uvicorn `5 s`, Gunicorn `2 s`), the app sends `TCP FIN` at the exact millisecond the LB writes a new HTTP request onto that socket -> intermittent ghost **`502 Bad Gateway`** errors (ALB logs show `target_processing_time = -1`).

### Non-Negotiable Alignment Rule
**App `keepAliveTimeout` MUST strictly exceed upstream LB idle timeout** (`+5 s` safety margin):

| Runtime | Required Config Behind `60 s` ALB | Critical Companion Setting |
| :--- | :--- | :--- |
| **Node.js / Fastify / Express** | `server.keepAliveTimeout = 65_000` | **`server.headersTimeout = 66_000`** (MUST exceed `keepAliveTimeout`!) |
| **Python / Uvicorn** | `--timeout-keep-alive 65` | `--timeout-graceful-shutdown 30` |
| **Python / Gunicorn** | `--keep-alive 65` | `--graceful-timeout 30` |
| **Go `http.Server`** | `IdleTimeout: 65 * time.Second` | `ReadHeaderTimeout: 10 * time.Second` |

---

## 6. Graceful Shutdown & Probe Semantics

Deployments cause zero `502`s only when container lifecycle hooks and process signal handlers cooperate (see `ship-ops` for Kubernetes manifest rollout controls):

1. **Wait for LB/Service Endpoint Deregistration (`preStop`):** Configure a container `preStop` sleep of **`5–15 s`** so load balancers and kube-proxy remove the pod IP before the socket closes.
2. **Trap `SIGTERM` & Drain Cleanly:** Stop accepting new connections, allow in-flight requests **`15–30 s`** to complete, flush telemetry/outbox buffers, close DB and Redis pools cleanly, and exit `0`.
3. **Grace Period Math:** Set `terminationGracePeriodSeconds >= preStop_s + drain_s + 10` (e.g., `10 + 30 + 10 = 50 s`).
4. **Strict Probe Separation:**
   - **`/health/live` (`livenessProbe`):** Check **local process liveness ONLY** (event loop / HTTP listener responds). **NEVER query PostgreSQL, Redis, or external APIs in `livenessProbe`** — a 3-second DB blip would trigger simultaneous cluster-wide pod restarts and amplify the outage.
   - **`/health/ready` (`readinessProbe`):** Verify local startup + critical dependency reachability (with short timeout `<= 1 s`) so traffic shifts away without killing healthy processes.

```typescript
// Node.js keep-alive + SIGTERM graceful drain baseline
server.keepAliveTimeout = 65_000;
server.headersTimeout = 66_000;

process.on('SIGTERM', () => {
  server.close(async () => {
    await dbPool.end();
    await redis.quit();
    process.exit(0);
  });
});
```
