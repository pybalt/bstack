# Observability & Telemetry Engineering

## 1. High-Cardinality Wide Structured Events

Pre-aggregated counters answer *known* questions; **wide structured events** answer *unknown-unknown* production incidents without redeploys.

- **Emit One Wide Event per Service Hop:** Attach request timing (`duration_ms`), outcome (`http.response.status_code`, `error.type`), build provenance (`service.version`, `git.sha`, `feature_flags.*`), and high-cardinality context (`user_id`, `tenant_id`, `region`, `device`, `build`).
- **Route & Parameter Extraction Invariant:** When tracing libraries omit concrete route dimensions, explicitly attach `http.route`, `http.route.param.*` (e.g., `http.route.param.team_id`), and `http.route.query.*` (e.g., `http.route.query.sort_dir`).
- **Dynamic P99 Slicing Without Schema Migrations:** Because raw `duration_ms` and high-context attributes live on each structured event, compute P99 latency per minute dynamically (`PERCENTILE_DISC(0.99)`) grouped by `http.route`, `region`, `build`, or `tenant_id` on the fly — never lock yourself into pre-baked metric tags.
- **Context-Qualified Comparisons:** Never compare raw P50/P99 across heterogeneous client/device environments without slicing context (e.g., cold mobile startup taking `1s` on flagship hardware vs. `10s` on low-end devices).
- **Correlation vs. Security Isolation:** Naive cross-service data correlation can leak cross-tenant PII or violate compliance boundaries. Design telemetry schemas as a shared, redacted contract preserving tenant isolation while still emitting compliance evidence.

---

## 2. Heatmaps Over Misleading Percentiles

Percentiles (`P50`, `P95`, `P99`) hide multimodal latency distributions and localized resource ceilings.

- **Use Heatmaps for Cluster & Latency Distributions:** Plot CPU/memory utilization and request latency as heatmaps to expose bimodal queues, `100%` node saturation pockets, and silent request blocking that an averaged cluster percentile smooths away.
- **Pair with Four Golden Signals:** Watch **Latency** (tail distribution via heatmap + P99), **Traffic**, **Errors**, and **Saturation** (indirect early saturation warning via 1-minute P99 latency alongside CPU/memory/queue depth) to build intuition for the system's operating envelope before traffic hits the cliff.

---

## 3. Tail Sampling, Dynamic Rate Limiting & Local Buffering

Head-based random sampling drops the exact 0.1% slow/errored traces you need during an outage. Use **tail-based sampling** with guaranteed outlier capture:

- **Outlier Guarantee (`> 500 ms` & Errors):** Designate any trace with `duration_ms > 500 ms` or error status for guaranteed tail capture at `outlierEventsPerSec`.
- **Dynamic Budget Rate Limiting (`targetEventsPerSec`):**
  - Rate-limit ordinary healthy traces to stay inside the configured `targetEventsPerSec` ingestion budget.
  - When traffic dips below budget (`(requestsInPastMinute / 60) < targetEventsPerSec`, i.e., `requestsInPastMinute < targetEventsPerSec * 60`), dynamically set **`sampleRate = 1.0`** so low-traffic environments capture 100% fidelity automatically.
- **Stateful Gateway Required for Tail Sampling (Never DaemonSet-Only):** Tail-based sampling fails on per-node `DaemonSet` collectors because spans of a single distributed trace scatter across nodes. Route node `DaemonSet` collectors via the OTel `loadbalancing` exporter (hashed by `traceID`) into a stateful **Gateway Collector tier** so every span of a trace lands on the same sampling instance.
- **Local Buffering & Failover Paths:** Configure collectors/agents to buffer telemetry locally (memory + disk spill queue) and route to failover endpoints when the primary telemetry backend is degraded — never drop incident visibility because the observability vendor had a blip.

---

## 4. OpenTelemetry Collector, OpAMP & Pipeline Architecture

### Cluster Instrumentation Standard
- Deploy **OpenTelemetry Collector** as a Kubernetes **`DaemonSet`** with the **`kubeletstats` receiver** and **`k8sattributes` processor** so every pod span/log automatically inherits pod, namespace, node, and deployment metadata; forward traces via the **`loadbalancing` exporter** (routed by `traceID`) into a stateful **Gateway Collector tier** before running tail-based sampling.
- **OpAMP Fleet Management:** Use **OpAMP (Open Agent Management Protocol)** across collector fleets for standardized health reporting, remote configuration fetching, and safe staged pipeline rollouts.
- **Monitor the Telemetry Pipeline Itself:** Track live collector throughput, dropped-span count, export error rate, and queue latency on dedicated pipeline dashboards.

### Pipeline Storage & Availability Targets
- **Stateless Receiver → Ordered Log:** Validate incoming telemetry with stateless receivers that produce to an ordered partitioned log (e.g., Kafka fixed-index rows so two consumers at the same index see identical record order and stateless receivers restart cleanly without write conflicts).
- **Scale Vertically First; Keep Replication Orthogonal to Sharding:** Exhaust modern vertical host capacity before introducing sharding network overhead. When fault tolerance is required, replicate each shard across configurable replicas (e.g., Raft-coordinated `ReplicatedMergeTree`) independently of shard count.
- **Global Monitoring Redundancy:** Run **`>= 2` global aggregation replicas** for top-level alerting diversity, and shard datacenter collectors into a lightweight **scraping-only layer** feeding a dedicated **aggregation/rule-evaluation layer** to avoid RAM/CPU exhaustion.
- **Internal Observability SLO Benchmarks:**
  - **Data availability:** `99.95%` of submitted events queryable in `< 60 seconds`.
  - **Data reliability:** `99.99%` of accepted events persisted to disk.
  - **Query responsiveness:** `85%` of standard board/builder queries return in `< 5 seconds`; `85%` of complex deep-dive queries return in `< 30 seconds`.

---

## 5. Observability-Driven Development & AI CI Static Checks

AI-assisted coding produces commits that are **`3.4x` longer** with **`5.5x` more net impact**, making ad-hoc string-typed telemetry drift fast.

- **OpenTelemetry Weaver in CI/CD:** Run **OpenTelemetry Weaver** static schema checks in CI pipelines to fail builds whenever code introduces undocumented metric/attribute names, wrong units, or broken semantic conventions.
- **Centralize Telemetry Helper Libraries:** Provide shared typed helper functions and constants for span names, route attributes, and error codes so both humans and code-generation tools emit consistent signals.
- **Machine-Readable Field Metadata:** Document every custom telemetry attribute with crisp descriptions and units (e.g., `duration_ms` in milliseconds, `300 ms` SLO threshold) so automated triage workflows and engineers do not misread units or semantics during SEV1 pressure.
- **Explicit Expectations Over Sedimentary Layers:** Implicit system behaviors break silently during migrations and rewrites. Separate operational expectations (SLIs, telemetry contracts, invariant checks) explicitly from legacy implementation code.

---

## 6. Observability FinOps & Kubernetes Infrastructure Flexibility

### Observability Spend Governance (`20–30%` Budget Threshold)
- Observability routinely reaches **`20–30%` of total infrastructure spend** at scale.
- **Optimize Smartly — Never Blind-Slash Ingestion:**
  - Blanket cost cuts that drop high-cardinality fields or blind critical paths increase incident duration and long-term operational cost.
  - Reduce bill without losing diagnostic power via: tail sampling (`> 500 ms` outliers + `targetEventsPerSec` cap), dropping unqueried high-churn debug logs, enforcing OTel Weaver attribute cardinality limits, and tiered retention.

### Kubernetes Migration & Ephemeral Workloads
- **Karpenter / Node Termination Handler (~2-Minute Lame-Duck Period):** When workloads tolerate periodic pod migration (spot/consolidation), use **Karpenter** or Node Termination Handler with a **`~2-minute` lame-duck period** to stop accepting new traffic, drain in-flight requests cleanly, and flush buffered telemetry before termination.
- **Ephemeral Dedicated Environments:** Shared test/staging resources cause contention, flaky retries, and distorted P50/P99 latency. Provision short-lived ephemeral environments with known capacity to reduce investigation wait time; remember that higher fan-out and batch size inherently increase failure count.
