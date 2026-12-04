# ADR-XXXX: <Short Decision Title>

- **Status:** Proposed | Accepted | Superseded by ADR-YYYY
- **Date:** YYYY-MM-DD
- **Scope:** `<service / bounded context / contract>`
- **Availability & Latency Target:** e.g., `99.99%` (`<= 52.60 min/yr`), `p99 <= 250 ms`

---

## 1. Domain Context & Problem Statement

> Guard against the **Out-of-Context antipattern**: document the exact workload shape, team topology, regulatory boundaries, and traffic math driving this decision.

- **Current Workload:** `<QPS normal / peak, payload size KB, read:write ratio, data size MB/GB>`
- **Implicit Characteristics Surfaced:** `<availability, consistency, tenant isolation, auditability>`
- **Integrators vs. Disintegrators (if service/module boundary):**
  - *Integrators (pull together):* `<ACID invariants, chatty joins, shared release cycle>`
  - *Disintegrators (pull apart):* `<independent scaling, distinct SLA tiers, fault isolation>`

---

## 2. Weighted Decision Criteria

Assign explicit weights (sum = `100%`) BEFORE scoring options so trade-offs reflect this system's real priorities.

| Criterion | Weight | Rationale |
| :--- | :---: | :--- |
| Data Consistency / ACID Guarantees | `35%` | `<e.g., financial ledger must reject double-spend>` |
| Tail Latency (`p99`) & Bandwidth | `25%` | `<e.g., payload * QPS bandwidth ceiling>` |
| Operational Simplicity / Fault Isolation | `25%` | `<e.g., team size and on-call budget>` |
| Independent Deploy / Scale Elasticity | `15%` | `<e.g., peak burst asymmetry>` |

---

## 3. Options Evaluated

| Option | Consistency (35%) | Latency (25%) | Simplicity (25%) | Elasticity (15%) | Weighted Score | Fatal Flaws / Traps |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **A. <Recommended Option>** | 5 | 4 | 5 | 3 | **4.45** | `<explicit trade-off accepted>` |
| **B. <Alternative 1>** | 3 | 5 | 2 | 5 | **3.55** | `<e.g., requires AEO Saga + compensating txns>` |
| **C. <Alternative 2>** | 4 | 2 | 3 | 4 | **3.25** | `<e.g., stamp coupling bandwidth > 1 GB/s>` |

---

## 4. Decision & Invariants

State the chosen architecture clearly and list the **non-negotiable invariants** required to keep it safe:
1. `<e.g., Stay inside Modular Monolith; isolate billing schema; zero cross-schema table joins>`
2. `<e.g., Use Transactional Outbox with FOR UPDATE SKIP LOCKED for async notifications>`
3. `<e.g., Replicated cache capped at <100 MB with peak collision rate <0.02%>`

---

## 5. Consequences, Risks & Rollback Trigger

- **Accepted Trade-offs:** `<what we consciously gave up>`
- **Revisit / Split Trigger:** `<measurable metric that invalidates this ADR, e.g., p99 > 400 ms or working set > 100 MB>`
- **Executable Fitness Function:** `<CI check, linter, load test, or telemetry alert enforcing this decision automatically>`
