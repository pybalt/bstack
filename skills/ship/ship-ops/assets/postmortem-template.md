# Blameless Incident Postmortem

> **Mandatory Trigger:** Any SEV1/SEV2 incident OR any single incident consuming **`> 20%`** of the rolling 4-week error budget.
> **SLA:** Draft within **`24–48 hours`**; peer review completed within **`5 business days`**.
> **Culture Rule:** Assume every responder acted rationally with the information and tools available at the time. Focus strictly on systems, guardrails, telemetry, and processes — never blame individuals.

---

## 1. Incident Metadata

| Field | Value |
| :--- | :--- |
| **Incident ID** | `<INC-YYYY-NNN>` |
| **Title** | `<Concise user-facing symptom>` |
| **Severity** | `SEV1 / SEV2 / SEV3` |
| **Start – Mitigated – Resolved (UTC)** | `<YYYY-MM-DD HH:MM>` – `<HH:MM>` – `<HH:MM>` |
| **Total User-Impact Duration** | `<X minutes>` |
| **Error Budget Consumed (4-Week Rolling)** | `<X.X%>` *(Policy gate: `> 20%` postmortem / `>= 100%` feature freeze)* |
| **Incident Roles** | IC: `<name>` · Scribe: `<name>` · Comms: `<name>` · SMEs: `<names>` |
| **Postmortem Authors (incl. co-author)** | `<primary-author>`, `<co-author>` |
| **Related `ops/*` Trap ID(s)** | `<e.g., ops/poison-pill-unbounded-config, ops/metastable-retry-storm>` |

---

## 2. Executive Summary & Quantified User Impact

- **What happened (2–3 sentences):** `<Clear description of user-facing failure, affected Critical User Journey, and how mitigation restored service.>`
- **Quantified impact:** `<Affected % of requests/users, regions/cohorts, failed orders/jobs, peak MWMBR burn rate observed.>`
- **Detection vs. Mitigation lag:** Time to Detect (`TTD`): `<Xm>` · Time to Mitigate (`TTM`): `<Xm>` · Time to Resolve (`TTR`): `<Xm>`.

---

## 3. Trigger vs. Contributing Factors (Systems Framing)

Avoid reducing a complex failure to a single human error. Document all three planes:

1. **Immediate Trigger:** `<Deploy SHA, config push, traffic burst, dependency slowdown, or cache flush that crossed C_norm - L_norm.>`
2. **Detection Gap:** `<Why did MWMBR / canary scoring / preflight fail to catch this earlier?>`
3. **Rollout / Guardrail Gap:** `<Why did blast radius reach production — missing ring, missing schema/size/shrinkage check, missing flag, or untested rollback?>`
4. **Sustaining / Recovery Amplifier:** `<Did retries, thundering-herd reconnects, control-plane self-dependency, or missing load shedding prolong outage?>`

---

## 4. Incident Timeline (Strict UTC)

| Time (UTC) | Actor / Source | Event, Decision, Command, or Metric Inflection |
| :--- | :--- | :--- |
| `HH:MM` | `Deploy / System` | `<Trigger event or release SHA promoted>` |
| `HH:MM` | `Alert / User` | `<First signal — MWMBR 14.4x page or customer report>` |
| `HH:MM` | `IC / SME` | `Step 0 check: ruled in/out own deploys, synthetic probes, and load tests` |
| `HH:MM` | `SME` | `<Mitigation applied: Kill Switch / LKG Rollback / Edge Load Shed>` |
| `HH:MM` | `Telemetry` | `<Exact RED/USE recovery confirmation; short-window alert cleared>` |
| `HH:MM` | `IC` | `<Incident resolved; monitoring window closed>` |

---

## 5. What Went Well & Where We Got Lucky

- **What went well (preserve these guards):**
  - `<e.g., Ops kill switch was independent of primary DB and cut 5xx within 45s.>`
- **Where we got lucky (near-misses to harden):**
  - `<e.g., Outage occurred outside peak traffic; single SME happened to be online (15m vs 45m risk).>`

---

## 6. Verifiable Action Items (Anti-Theater Gate)

> **Hard Review Filter — REJECT immediately:** *"Be more careful"*, *"Remind devs to double-check configs"*, *"Add manual VP sign-off"*, or any P0/P1 item missing a **Tracker ID**, **Owner**, **Due Date**, or **Binary Verification Test**.

| Tracker ID | Priority | Systemic Fix (Code / Lint / Alert / Ring / Game Day) | Owner | Due Date | Binary Verification Test |
| :--- | :---: | :--- | :--- | :---: | :--- |
| `<ISSUE-101>` | `P0` | `<e.g., Add config >20% shrinkage & max-bytes gate to CI via release_preflight.py>` | `<owner>` | `<YYYY-MM-DD>` | `<CI job fails on truncated fixture; PR link>` |
| `<ISSUE-102>` | `P0` | `<e.g., Add MWMBR 14.4x 1h/5m AND-gate page rule with linked runbook>` | `<owner>` | `<YYYY-MM-DD>` | `<Promtool unit test passes; test page verified>` |
| `<ISSUE-103>` | `P1` | `<e.g., Enforce 1%->10%->50%->100% ring rollout on config pipeline>` | `<owner>` | `<YYYY-MM-DD>` | `<Staging dry-run auto-halts on injected 1% 5xx>` |

---

## 7. Closure Sign-Off

- [ ] Error-budget consumption logged against rolling 4-week budget (and feature freeze activated if `>= 100%`).
- [ ] All P0/P1 action items linked to active issue tracker IDs with binary verification tests.
- [ ] Failure pattern handed off to regression suite / fault-injection tests and `qa-verify` closure.
