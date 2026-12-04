# Feature Flags & Progressive Delivery

## 1. Feature Toggle Taxonomy (4 Types, Strict TTLs)

Never treat all flags identically. Classify every flag at creation time into one of four lifecycle categories — mixing short-lived release toggles with long-lived entitlements causes permanent configuration debt (`ops/combinatorial-flag-explosion`):

| Toggle Type | Purpose | Longevity | Dynamism | Max TTL | Mandatory Hygiene & Cleanup Rule |
| :--- | :--- | :--- | :--- | :---: | :--- |
| **`release`** | Decouple code deploy from user release; dark-launch incomplete features or Expand-Contract read cutovers | Short (days–weeks) | Low (static / ring / cohort) | **`14–30d`** | Create cleanup ticket at creation; **fail CI** if `expires_at < today`; delete dead code branch immediately on 100% soak. |
| **`experiment`** | A/B & multivariate testing via deterministic per-user hash | Medium (weeks) | High (per-request user hash) | **`30–60d`** | Auto-expire upon statistical significance or max TTL; purge losing branch and flag together. |
| **`ops`** *(Kill Switch)* | Runtime circuit-break or graceful feature degradation under load / dependency failure | Short OR permanent | Medium–High | **Permanent or `90d`** | Maintain a small, curated catalog; drill in quarterly game days; **must not depend on failing DB, auth, or control plane** to flip. |
| **`permission`** | Tiered product entitlements (internal beta, enterprise plan, regional compliance) | Long (years) | High (per-request authz) | **Product lifecycle** | Store in dedicated entitlement/authz service — **never** embed in ephemeral release-flag manifests. |

---

## 2. Append-Only Tombstoned Registry (The Knight Capital Invariant)

In the Knight Capital SMARS outage (`$440M` lost in `45 minutes`), a deprecated flag identifier (`Power Peg`) from nine years earlier was reused for a new feature while a manual deploy missed 1 of 8 production servers — flipping the flag woke dormant legacy execution code on the un-updated node.

Enforce four non-negotiable invariants via `scripts/release_preflight.py --flags-file assets/feature-flags-registry.yaml`:
1. **Append-Only Tombstones (Zero Name Reuse):** Every retired flag name moves permanently into the `tombstoned:` registry. CI MUST block any new flag whose identifier collides with a tombstoned name (`ops/zombie-flag-reuse`).
2. **Required Metadata Schema:** Every active flag MUST declare `name`, `type` (`release|experiment|ops|permission`), `owner`, `created_at`, `fallback` (safe default), and — for `release`/`experiment` flags — `expires_at` and `cleanup_ticket`.
3. **Bound Combinatorial Explosion (`2^n`):** Keep active short-lived flags strictly bounded. Expired flags fail `release_preflight.py` (`NO-GO`) until either deleted or explicitly renewed with documented rationale.
4. **Verify 100% Fleet Version Parity Before Toggling:** Confirm every pod/server in the target ring runs the expected immutable build digest before enabling a release flag — never flip a flag across a mixed-version fleet unless explicitly designed for N-1/N+1 coexistence.

---

## 3. Fail-Closed Local Caching & Break-Glass Independence

Feature-flag evaluation sits on the hot request path and must NEVER become a single point of failure:
- **Local LKG Caching:** SDKs/daemons MUST sync flag rules asynchronously and cache the **Last-Known-Good (LKG)** ruleset in local memory/disk. Never issue synchronous blocking RPCs to a remote flag provider per request.
- **Fail-Closed Safe Defaults:** Every flag call in code MUST specify an explicit deterministic fallback (`false` for unlaunched features, `degraded_safe` for ops kill switches) if local cache is absent or corrupt.
- **Control-Plane Independence for Ops Kill Switches:** Ops kill switches must remain flippable via static config push, edge CDN/KV, or out-of-band CLI even if the primary database, auth provider, or flag SaaS UI is completely down (`ops/control-plane-self-dep`).
- **Flag Manifests Are Executable Code:** Apply the same schema, max-size, `>20%` shrinkage fail-safe, and progressive ring rollout to dynamic targeting manifests as to any production config push (`ops/poison-pill-unbounded-config`, `ops/config-unringed-push`).

---

## 4. Gradual Rollouts, Client Fan-Out & Rate-Limited Launches

When realistic full-scale staging environments are impractical, combine feature flags with controlled traffic shaping:
- **Progressive Percentage Rollout (`0% -> 0.1% -> 1% -> 10% -> 50% -> 100%`):** Dark-launch code at `0%`, expose internal dogfooders first, then step through rings while watching CUJ RED metrics and error-budget burn.
- **Staged Mobile / Thick-Client Rollouts:** When a new mobile or desktop client release changes polling frequency, retry behavior, or API call fan-out, roll out client percentages gradually (`1% -> 5% -> 20% -> 50% -> 100%`) and measure backend traffic amplification at every tier before expanding.
- **Invite-Gated Service Launches:** For brand-new services with untested write/cache envelopes, ship behind an **invite system that caps daily signups** rather than an unbounded public launch — ramp daily invite quotas only after load-tested capacity confirms `N + 2` headroom.
- **Gate New Defensive & Policy Paths:** Never ship unflagged latent code paths that activate on rare data shapes (Google Cloud Service Control outage: latent null-pointer code shipped 2 weeks prior detonated globally when blank policy rows arrived). Gate every new enforcement or parsing branch behind a flag and soak it through rings.
