# SLOs, Burn Rates & Error Budgets

## 1. Designing Meaningful SLIs (User Pain, Not Host Noise)

An SLI measures **user-facing Critical User Journeys (CUJs)** — availability, latency, durability, freshness — never raw host CPU or memory utilization (`ops/symptom-cpu-alert-fatigue`). Specify exact measurement boundaries and validity conditions for every SLI.

### Root-Span Event Qualifiers vs. Naive Averages
- Express event-based SLIs as a 3-state classifier (`true` = good, `false` = bad, `null` = excluded) using `IF()` and `AND()` over the **root span** of a multi-span workflow so child spans do not double-count failures:
  ```text
  Qualifier: CONTAINS($name, "checkout") AND NOT(EXISTS($trace.parent_id))
  GoodEvent: IF(Qualifier, AND($http.response.status_code < 500, $duration_ms <= 300), NULL)
  ```
- **Why Averages Lie:** If `1%` of requests take `10x` the mean while the remaining `99%` run `2x` faster than the mean, an average latency chart looks healthy while `1%` of users experience severe timeouts.
- **Shape the Distribution Curve:** Define multi-tier latency targets when tail shape matters (e.g., `90%` of `Get` RPCs `< 1 ms`, `99%` `< 10 ms`, `99.9%` `< 100 ms`).
- **Separate Heterogeneous Workloads:** Never blend interactive latency clients with batch/throughput clients in one SLO — define separate targets (e.g., interactive reads P99 `< 100 ms` vs. throughput `Set` RPCs `95% < 1 s`).
- **Data Integrity & Durability SLIs:** Anchor integrity targets to repair speed. Example: `99.99%` good bytes across a `2 GB` artifact allows `<= 200 KB` corruption; detecting and repairing corruption within `30 minutes` preserves `99.99%` **annual** availability (`~52.6m/yr`), NOT a 30-day window (`4.32m/30d`).
- **Non-Deterministic AI / Model Serving SLIs:** Measure time-to-first-token, eval pass rate, and domain invariant compliance (e.g., if a pricing/optimization model predicts `$20` savings while deterministic engine checks `$0.50`, flag as hallucination, discard output, add scenario to eval suite, and block future deploys until resolved).

### Low-QPS Guardrail (`< 10 RPS`)
- Below **`~10 RPS`**, request-ratio burn rates trigger false SEV1 pages on 1–2 transient errors (`ops/low-qps-sli-noise`).
- **Fix:** Switch to **time-windowed good-minutes SLIs** (fraction of 1-minute buckets meeting the threshold), attach deterministic **synthetic canary probes** at steady cadence, or widen the short alert window to `S >= 15m`.

---

## 2. Exact SRE Error-Budget & MWMBR Math

Given target `SLO` (e.g., `0.999` for `99.9%`) and rolling compliance window `W` (`30d = 720h = 43,200m`; `28d = 672h = 40,320m`):

- **Error Budget Ratio:** `EB = 1 - SLO`
- **Allowed 100%-Downtime Minutes:** `Downtime_m = EB * W_m`
  - `99.5%`: `216.0m` (30d) / `201.6m` (28d)
  - `99.9%`: `43.2m` (30d) / `40.32m` (28d)
  - `99.95%`: `21.6m` (30d) / `20.16m` (28d)
  - `99.99%`: `4.32m` (30d) / `4.03m` (28d) / `~52.6m` (year)
- **Observed Burn Rate:** `BR = observed_error_rate / EB` (`BR = 1.0` exhausts `100%` of budget exactly at window end; Time-to-Exhaustion `TTE = W_h / BR`).
- **Burn-Rate Threshold for Budget Fraction `f` over Long Window `L_h`:** `BR_thresh = (f * W_h) / L_h`.
- **Short-Window `AND` Gate (`S = L / 12`):** Every paging/ticketing alert MUST require **both** the long window `L` AND the short window `S = L / 12` to exceed `BR_thresh`. Without `S`, a `1h` alert stays stuck firing for `55m` after recovery (`ops/single-window-alert-flapping`); with `S = L/12`, reset time is bounded to `<= S`.
- **Detection Time for Outage Error Rate `e`:** `t_detect = (f * EB * W_m) / e`. For `99.9%` / 30d (`f = 2%`, `e = 100%`): `0.02 * 43.2m = 0.864m ≈ 52 seconds` (+ scrape interval).

### Canonical Multi-Window, Multi-Burn-Rate (MWMBR) Alert Table (30d = 720h)

| Tier | Severity | Burn Rate | Long Window (`L`) | Short Window (`S = L/12`) | Budget Consumed (30d / 28d) | Error Rate @ `99.9%` | Time to Exhaust (30d) | Max Reset |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fast Burn** | **Page (SEV1/2)** | **`14.4x`** | `1h` | `5m` | `2.0%` / `2.14%` | `1.44%` | `50h (~2d)` | `5m` |
| **Slow Burn** | **Page (SEV2)** | **`6.0x`** | `6h` | `30m` | `5.0%` / `5.36%` | `0.60%` | `120h (5d)` | `30m` |
| **Mid Burn** *(opt)* | **Ticket** | **`3.0x`** | `1d` (`24h`) | `2h` | `10.0%` / `10.71%` | `0.30%` | `240h (10d)` | `2h` |
| **Budget Drift** | **Ticket** | **`1.0x`** | `3d` (`72h`) | `6h` | `10.0%` / `10.71%` | `0.10%` | `720h (30d)` | `6h` |

*Run `python3 scripts/slo_burn_calc.py budget --slo 99.9 --window-days 28 --prom-rules` to compute exact thresholds and emit ready-to-deploy Prometheus Alertmanager rules.*

### Prometheus MWMBR Rule Pattern (`99.9%` SLO, `EB = 0.001`)

```yaml
- alert: CheckoutFastBurnPage
  expr: |
    (
      job:sli_error_ratio:rate1h{service="checkout"} >= (14.4 * 0.001)
      and
      job:sli_error_ratio:rate5m{service="checkout"} >= (14.4 * 0.001)
    )
  labels:
    severity: page
  annotations:
    summary: "Fast error-budget burn (14.4x): ~2% budget spent in 1h"
    runbook: "https://runbooks.internal/checkout/fast-burn"
```

---

## 3. Enforceable Error-Budget Policy Gates

Error budgets are **velocity decision contracts**, not passive dashboards. Agree on policy triggers with product leadership *before* an outage happens:

| Policy Trigger | Mandatory Action | Exceptions & Lift Condition |
| :--- | :--- | :--- |
| **Single incident `> 20%`** of rolling 4-week EB | Mandatory **Blameless Postmortem** + `>= 1` tracked **P0 systemic fix** | Fires even when remaining 4-week budget is still positive. |
| **`100%` of rolling 4-week EB exhausted** | **Feature Freeze** — halt all feature launches (backend, client, config flags) | **Only** P0 reliability fixes, security patches, and critical data fixes may ship. Freeze lifts when rolling 4-week EB returns positive. |
| **Mature service with `SLO > 99.99%`** | Use **quarterly** budget resets instead of monthly/4-week | Monthly allowable downtime (`< 4.32m`) is smaller than one single-region failover; quarterly windows prevent perpetual freeze-thaw thrashing. |
| **External cause** (ISP/cloud region outage, already-frozen downstream, approved load test) | Exempt from team feature freeze | Still audit softening hard dependencies (caching, graceful degradation). Owned bugs, bad configs, or missing timeouts/fallbacks are **never** exempt. |

Evaluate live burn & policy compliance deterministically via:
```bash
python3 scripts/slo_burn_calc.py eval \
  --slo 99.9 --window-days 28 \
  --bad-1h 180 --total-1h 10000 --bad-5m 16 --total-5m 1000 \
  --eb-consumed-pct 45 --incident-eb-pct 24
```

---

## 4. SLO Tooling Governance (Buy 90% / Build Only for 3–5 Weird Services)

- **Default to vendor/standard SLO tooling for `80–90%` of services.**
- **Cap custom SLO engineering to the `3–5` services with genuinely unique requirements** (multi-stage async pipelines, specialized financial settlement, custom ML durability SLIs), preferring thin wrappers over vendor APIs.
- Internal custom SLO platforms built without dedicated product management rot quickly: poor UX causes teams to ignore dashboards and abandon SLO-driven releases.

---

## 5. Monitoring Output Discipline (Pages vs. Tickets vs. Logging)

Limit monitoring outputs strictly to **three** channels — eliminate email alert spam requiring human parsing:

1. **Pages (Immediate Human Action — Response SLO in Minutes):**
   - Triggered exclusively by automated interpretation of user-facing MWMBR burn (`14.4x` / `6.0x`).
   - Every page MUST link to an executable runbook.
   - Audit every paging event weekly (*"Should that alert have paged?"*); if an alert is triaged as transient repeatedly, either fix the underlying instability or delete/demote the alert rule.
2. **Tickets (Planned Action — Response SLO in Hours / Days / Weeks):**
   - Triggered by slow burn (`3.0x` / `1.0x`), non-user-facing data corruption, or creeping capacity headroom.
   - Tracked as reactive operational work in the sprint queue.
3. **Logging (Zero Notification — Diagnostic & Audit Record):**
   - Everything else: debug traces, routine autoscaling, transient single-request retries. Never page on raw logs.
