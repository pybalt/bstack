# Incident Command, Metastable Breakout & Blameless Postmortems

## 1. Step 0 & The Honesty Law

Before declaring an external outage or paging half the company:
1. **Run Step 0 ("Was it our deploy, test, or probe?"):** Immediately inspect the last 60 minutes of binary deploys, config/flag pushes, DB migrations, synthetic canary jobs, load tests, and automated agent audit logs (`ops/self-induced-probe-alarm`).
2. **Avoid Observer-Effect Alarms:** Never run heavy scans or locking diagnostics directly against an already-pegged production instance; capture read-only snapshots or inspect replica/telemetry copies first.
3. **Enforce "Unverified != Clean":** Every incident update MUST be conclusion-first in UTC and explicitly separate **Evidence Verified** (exact metric/log/SHA observed) from **Unverified / Unknown** gaps. Never claim a dependency or cohort is healthy without direct proof.

---

## 2. Incident Command System (ICS) & SEV1–SEV4 Matrix

Enforce strict role separation — **the Incident Commander (IC) NEVER touches the keyboard to edit code, query logs, or run mitigation commands** (`ops/ic-touches-keyboard`):
- **Incident Commander (IC):** Holds decision authority, sets mitigation priority, assigns parallel investigation tracks, enforces sync cadence, resolves deadlocks.
- **Scribe:** Captures UTC timeline, exact commands run, metric inflection timestamps, hypotheses ruled in/out, and handoff state.
- **Communications Lead:** Publishes status-page updates, notifies executives/support, and shields SMEs from "ETA?" interruptions.
- **SMEs / Ops Leads:** Diagnose culprit subsystems and execute parallel service-restoration actions under IC coordination.

| SEV | Impact Definition | Activation & Roles | Internal SME Sync | Stakeholder / Status Page Cadence |
| :---: | :--- | :--- | :---: | :---: |
| **SEV1** | Global outage, core revenue/CUJ dead, data loss, or active security breach | Immediate 24/7 page; war room + IC + Scribe + Comms + SMEs + Exec notify | Every **`15 min`** | Every **`30 min`** until mitigated |
| **SEV2** | Severe core degradation or major user cohort broken; no viable workaround | Immediate page; IC + SMEs + Comms Lead (status page if user-visible) | Every **`15–30 min`** | Every **`30–60 min`** |
| **SEV3** | Partial/secondary feature degraded; workaround exists; minor SLO burn | Service on-call responder; no war room | As needed | Initial + resolution |
| **SEV4** | Cosmetic, internal tooling, or negligible user impact | Async ticket / next sprint; zero paging | Async | Ticket updates |

### Conclusion-First Incident Update Format (UTC)
```markdown
**[SEV<1-4> | <INVESTIGATING|IDENTIFIED|MITIGATING|MONITORING|RESOLVED>] <Service> — <YYYY-MM-DD HH:MM UTC>**
- **Impact:** <Broken CUJ, affected %, region/cohort>
- **Active Mitigation:** <Single highest-leverage action + owner>
- **Evidence Verified:** <Exact RED/USE signal or deploy SHA confirmed/ruled out>
- **Unverified / Unknown:** <Explicit gaps — never imply clean without proof>
- **Roles:** IC=<name> | Scribe=<name> | Comms=<name> | **Next Update:** <HH:MM UTC>
```

---

## 3. Triage Funnel & Strict Mitigation Priority

### Fault Localization Funnel: Golden Signals -> RED -> USE
1. **Four Golden Signals (System Top):** Latency, Traffic, Errors, Saturation -> confirm SLO burn and size blast radius.
2. **RED Method (Service Call Graph):** **R**ate (req/s), **E**rrors (err/s), **D**uration (P50/P95/P99 & heatmap) -> traverse downstream RPCs to isolate the exact failing service/route. *(Blind spot: misses resource saturation.)*
3. **USE Method (Culprit Node/Resource):** **U**tilization (% busy), **S**aturation (run-queue, connection-pool wait, lock queue), **E**rrors (NIC drops, disk I/O, OOM kills) -> isolate CPU, RAM, DB locks, or network bottlenecks. *(Blind spot: misses user experience.)*

### Mitigation Priority Order (Restore User SLO First, Debug Second)
Run **parallel restoration tracks** where safe, strictly prioritizing speed-to-recovery over root-cause elegance:
1. **Ops Kill Switch / Feature Toggle-Off (`< 1 min`):** If fault maps to a flagged path or non-essential subsystem, flip off immediately and verify RED metrics recover.
2. **Last-Known-Good (LKG) Rollback (`< 5 min`):** If a recent binary or config deploy correlates with onset AND state/schema is N-1 compatible, revert artifact/config atomically.
3. **Edge Load Shedding / Circuit-Breaking (Metastable Breakout):** If CPU/DB/queues stay `100%` pegged *after* rollback or toggle-off, you are trapped in a metastable state — shed non-critical traffic immediately (see §4).
4. **Roll-Forward Hotfix (Last Resort):** Permitted **ONLY** if (a) irreversible schema/state mutation prevents rollback, OR (b) root cause is 100% verified AND CI/CD deploys cleanly in `< 5 min`. Never guess-patch under SEV1 pressure.

*Cross-links:* Deep 4-phase code root-cause analysis and `git bisect` belong to `systematic-debugging`; code-level retry policies, jitter, and circuit-breaker implementations belong to `backend`.

---

## 4. Metastable Failure Physics & Breakout Protocol

A **metastable failure** occurs when a system operating in a vulnerable low-headroom state (small capacity margin `C_norm - L_norm`) gets hit by a transient overloading trigger (`m_trigL + m_trigC >= C_norm - L_norm`) that ignites a self-sustaining amplification feedback loop:
- **Knife-Edge Sensitivity:** As little as a **`2%` decrease in available CPU** or a **`+1 second` increase in trigger duration** can tip a borderline system into a multi-hour or multi-day outage (`1.5–73.5 hours` observed across production incidents). Common triggers include cache flushes (losing a `90%` cache hit rate explodes backend load `10x`, e.g., `300 RPS -> 3,000 RPS`), fail-slow hardware, and multiple simultaneous minor faults.
- **Retries Sustain >50% of Outages:** Unbounded client/service retries sustain **more than `50%` of studied metastable failures** and create up to **`100x` work amplification** (e.g., GCP Spanner thundering-herd restarts; GitHub AI/CI retry cascades).
- **Why Rollback & Autoscaling Fail:** Removing the original trigger (rolling back the bad deploy) **does NOT exit** a metastable failure once queues and retries self-sustain. Reactive autoscaling is often too slow and too expensive against `100x` amplification.

### Deterministic Breakout Sequence
1. **Monitor Overload Margin:** Track `L_sys(t) - C_sys(t)` and success rate; initiate shedding immediately when success rate drops below the critical SLO threshold.
2. **Direct Load Shedding at the Edge (Primary Escape):** Drop low-priority/non-critical traffic at the edge/LB until live load drops decisively **below the stable recovery threshold `C_stable`** (`L_sys(t) < C_stable`). If success rate continues dropping (long recovery loops can persist `100+ minutes` if shedding is timid), **shed harder** to drain GC, threads, and queues.
3. **Choke Sustaining Amplifiers:** Cap retry budgets (`<= 10%`), disable aggressive client retries, propagate end-to-end request deadlines so servers abort already-expired work, and enforce randomized backoff + jitter on reconnects.
4. **Increase `C_stable` Only If Shedding Is Insufficient:** Add emergency capacity after shedding stops queue growth, then ramp traffic back in stepped rings while watching saturation heatmaps.

---

## 5. Untrusted Production Telemetry & Ops Automation Safety

- **Production Logs Are Hostile Input (`AIOpsDoom`):** Attacker-controlled HTTP headers, user agents, payloads, and error strings flow verbatim into logs, traces, and alert annotations. Prompt injection embedded inside raw logs can hijack automated LLM ops agents into running destructive remediations.
- **Mandatory Ops Agent Guardrails:**
  - Treat ops automation as a **permission-gated junior responder**: **read-only by default**.
  - Sanitize, quote, and bound all freeform telemetry fields before passing them to any model or script.
  - Require **deterministic validation** (e.g., `slo_burn_calc.py` / `release_preflight.py`) and **explicit human approval** with a pre-verified rollback path before executing any production write, traffic shift, scaling cap override, or break-glass command.

---

## 6. On-Call Sustainability & Knowledge Distribution

- **Hard Incident Cap (`<= 2` Incidents per `12-Hour` Shift):** Assuming full resolution and follow-up takes ~`6 hours` per significant incident, cap sustainable on-call load at **max 2 incidents per 12-hour shift**. Flatten alert bursts by fixing root causes and deleting noisy pages.
- **Eliminate Single-Engineer Bottlenecks:** When incidents take **`15 minutes` if one specific engineer is online and `45 minutes` if they are absent**, institutional knowledge is dangerously concentrated. Distribute runbooks, telemetry context, and incident roles across the team.
- **Business-Hours Shadow & Postmortem Co-Authoring:** Copy production pages to onboarding engineers during business hours only (preventing sleep-deprivation burnout) and pair them as co-authors on live postmortems.
- **Reverse-Shadow Graduation Gate:** Have the onboarding engineer run primary response while a senior responder advises without modifying production state before entering solo rotation.

---

## 7. Blameless Postmortems & Anti-Theater Action Audit

- **Mandatory Triggers:** Any **SEV1/SEV2** OR any single incident consuming **`> 20%` of rolling 4-week error budget**. Draft within **`24–48 hours`**; complete peer review within **`5 business days`**.
- **Blameless Systems Lens:** Postmortems are learning mechanisms, never punishment. Assume responders acted rationally given the information and tools available at the time. Document **Trigger vs. Contributing Factors** across three planes: (1) Detection gap, (2) Rollout/guardrail gap, (3) Sustaining/recovery amplifier — plus **What Went Well** and **Where We Got Lucky**.
- **Action-Item Verification Gate (Ban "Be Careful" Theater):**
  Every P0/P1 action item MUST specify `[Owner | Priority | Issue Tracker ID | Due Date | Binary Verification Test]` (see `assets/postmortem-template.md`).
  - **REJECT (`ops/hollow-be-careful-postmortem`):** *"Remind developers to double-check configs"*, *"Add manual VP approval"*, *"Be more careful with migrations"*, or rollback-only summaries with zero root-cause fix.
  - **ACCEPT:** *"Enforce pre-submit config schema & >20%-shrinkage check in CI (`ISSUE-412`, verified by `release_preflight.py` test rejecting truncated policy)"*; *"Add MWMBR 14.4x 1h/5m page rule (`ISSUE-419`, verified by Promtool unit test)"*.
- **Close the Loop:** Feed recurring outage failure patterns into automated fault-injection regressions and `qa-verify` closure checks.
