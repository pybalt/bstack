# 1-Page Threat Model

> Keep this document to one concise page per feature, service, or trust-boundary change. Update before implementation and re-verify before release.

## 1. Scope & Target Baseline
- **System / Feature:** `<service-or-feature-name>`
- **Owner & Reviewer:** `<team/role>`
- **OWASP ASVS 5.0 Target Level:** `[ ] L1 (70 — public baseline)` · `[ ] L2 (253 — SaaS/PII/financial)` · `[ ] L3 (345 — high assurance)`
- **Exposure:** `[ ] Public Internet` · `[ ] Authenticated Multi-Tenant` · `[ ] Internal Admin` · `[ ] AI/Agentic Runtime`

## 2. Trust Boundaries & Data Classification

```text
[Untrusted Caller / Web / External API]
        |  (Boundary 1: TLS 1.3 Hybrid + AuthN + Rate Limit)
        v
[App / API / Agent Planner] ---> (Boundary 2: AuthZ + Schema/DTO + Taint Policy) ---> [DB / KMS / Tools / Egress]
```

| Asset / Data Store | Classification (Public / Internal / Confidential / Restricted) | Retention / Shelf-Life ($Y$) | Encryption in Transit & At Rest | Tenant Isolation Mechanism |
| :--- | :--- | :--- | :--- | :--- |
| `<e.g., Customer PII DB>` | `Restricted` | `10 years` | `TLS 1.3 (X25519MLKEM768) / AES-256-GCM` | `Row-level tenant_id predicate + KMS DEK` |
| `<e.g., Auth Tokens / Keys>` | `Restricted` | `15 min / 90 d` | `TLS 1.3 / KMS-wrapped` | `Per-tenant issuer/audience` |

## 3. PQC & HNDL Horizon Check (Mosca's Theorem: $X + Y > Z$)
- **Migration Time ($X$):** `<years to migrate & re-encrypt>` · **Data Shelf-Life ($Y$):** `<years data must stay confidential>` · **CRQC Horizon ($Z$):** `<planning bound, e.g., 2030 NIST IR 8547>`
- **HNDL Risk ($X + Y > Z$)?** `[ ] Yes — hybrid PQC KEX mandatory now` · `[ ] No — track in CBOM`
- **Crypto-Agility & CBOM Check:**
  - [ ] External TLS/SSH uses `X25519MLKEM768` / `mlkem768x25519-sha256` (no MTU middlebox drop).
  - [ ] All symmetric primitives are 256-bit (`AES-256-GCM` / `XChaCha20-Poly1305`), hashes >= `SHA-256` (`SHA-384/512` for CNSA 2.0).
  - [ ] Schemas & wire envelopes are variable-length (`{alg_id, key_id, payload}`) — handles 3.3–4.6 KB `ML-DSA` signatures.
  - [ ] CycloneDX 1.6 CBOM updated (`scripts/security_static_scan.py --mode pqc --cbom cbom.cdx.json`) listing all `nistQuantumSecurityLevel: 0` assets.

## 4. AI / Agentic Lethal Trifecta Check *(Complete if LLM/Agent/MCP is in scope)*
- **Leg 1 — Private Data Access:** `[ ] Yes` `[ ] No` *(describe scope)*
- **Leg 2 — Untrusted Content Ingestion:** `[ ] Yes` `[ ] No` *(web, email, docs, tickets, third-party MCP outputs)*
- **Leg 3 — External Comms / State-Mutating Tools:** `[ ] Yes` `[ ] No` *(HTTP egress, email, Slack, DB write, shell)*
- **If all 3 are Yes (BLOCKER):** State how >=1 leg is structurally severed (e.g., CaMeL P-LLM/Q-LLM + `STRICT` taint policy, read-only tool split, egress deny, raw-argument HITL gate, SHA-256 hash-pinned MCP manifests).

## 5. Top STRIDE Threats & Attack-Tree Mitigations

| # | STRIDE | Attack Path / Leaf Condition | Likelihood × Impact | Deterministic Mitigation (Code / OS / Network) | Trap ID / Ref |
| :-: | :--- | :--- | :---: | :--- | :--- |
| 1 | **S**poofing | Forged JWT (`alg: none` / wrong `aud`) | High | Hardcoded asymmetric `alg`, `iss`/`aud`/`nbf`/`exp`/`typ` allowlist | `sec/auth-jwt-alg-confusion` |
| 2 | **T**ampering | Cross-tenant ID guess (`BOLA`) or mass assignment (`BOPLA`) | High | Query `WHERE id=$1 AND tenant_id=$2`; strict allowlist DTOs | `sec/api-bola-bfla` |
| 3 | **R**epudiation | CRLF log injection or local log deletion after compromise | Med | Structured encoded logging to logically separate immutable store | ASVS `V16.4` |
| 4 | **I**nfo Disc. | SSRF to `169.254.169.254` / DNS rebinding / secret in CI logs | High | IMDSv2 hop=1, DNS-pinned IP check, no redirects, SHA-pinned CI | `sec/ssrf-imds-rebinding` |
| 5 | **D**oS | Unbounded expensive endpoint / agent cascade fan-out | Med | Rate limit + async queue + max depth/budget circuit breaker | `sec/agent-unbounded-cascade` |
| 6 | **E**oP | Container root escape / `pull_request_target` fork execution | High | Non-root `65532`, RO rootfs, `drop: ALL`, gVisor; no fork checkout | `sec/container-root-escape` |

## 6. Binary Verification Gates (Must Pass Before Merge / Release)
- [ ] `python3 scripts/security_static_scan.py <target> --cbom cbom.cdx.json` exits `0` (zero blocking secrets, sinks, CI hazards, or broken crypto).
- [ ] Negative AuthZ test proves User A receives `403`/`404` on User B's object ID and non-admin receives `403` on admin endpoints.
- [ ] SSRF negative test proves `169.254.169.254`, `127.0.0.1`, `::ffff:127.0.0.1`, and 302-to-internal redirect are rejected.
- [ ] Edge PQC probe (`openssl s_client -connect <host>:443 -groups X25519MLKEM768 -tls1_3`) completes cleanly through WAF/LB/DPI.
- [ ] If agentic: indirect prompt injection fixture cannot trigger external egress or unapproved state mutation.
