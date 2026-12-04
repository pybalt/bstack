---
name: security
description: "Use when designing or auditing application, API, cloud, container, CI/CD, or AI/agentic security; migrating to Post-Quantum Cryptography (PQC: ML-KEM, ML-DSA, SLH-DSA, RFC 10024 TLS 1.3, OpenSSH 10.0+) and generating CycloneDX 1.6 CBOMs; choosing cryptographic primitives (Argon2id, AES-256-GCM, HKDF, HMAC, TLS 1.3); enforcing OWASP ASVS 5.0, OWASP API Top 10, CSP Level 3, and SSRF/IMDSv2 controls; hardening GitHub Actions and supply chains (SHA pinning, OIDC, SLSA); securing LLM/agentic systems and MCP servers (OWASP ASI01-ASI10, Lethal Trifecta, CaMeL); threat modeling (STRIDE, attack trees); or running deterministic static security and secret scans. Skip for service-layer RBAC/ABAC/session architecture (use backend), agent loop/eval reliability (use ai-engineering), or production incident operations (use ship-ops)."
version: 1.0.0
author: Leonel Baltazar Bravo
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [security, appsec, pqc, cryptography, cbom, asvs, owasp, api-security, ai-security, agentic-security, mcp, supply-chain, cicd, ssrf, threat-modeling, secrets]
    related_skills: [backend, ai-engineering, ship-ops, adversarial-review, environment, qa-verify]
---

# Security Master Stack (PQC, AppSec, Supply Chain & Agentic Defense)

Prevent **silent trust-boundary collapses** across the full software lifecycle — Harvest-Now-Decrypt-Later exposure, broken cryptography, ASVS 5.0 and API authz bypasses, CI/CD runner takeovers, SSRF credential theft, and agentic prompt-injection exfiltration.

## When to Use — and Ownership Boundaries

- **Use when:** migrating to PQC or building CycloneDX 1.6 CBOMs; selecting crypto parameters (Argon2id, AEAD, HKDF, HMAC, TLS 1.3, OpenSSH 10.0+); enforcing OWASP ASVS 5.0, API Top 10, CSP Level 3, or SSRF/IMDSv2/container isolation; hardening GitHub Actions, OIDC publishing, or SLSA provenance; defending LLM/agent/MCP workflows (`ASI01`–`ASI10`, Lethal Trifecta, CaMeL); threat modeling; or running static security scans.
- **Cross-link instead of duplicating:**
  - Service-layer AuthZ topology (RBAC/ABAC/ReBAC, Opaque Session vs JWT architecture) → `backend`
  - Bounded agent step/cost loops, evals, and MAST reliability → `ai-engineering`
  - Production incident response, on-call triage, and rollbacks → `ship-ops`
  - Warehouse RLS/CLS SQL policies → `data`; VM/worktree/network harness ops → `environment`; PR review lenses → `adversarial-review`; E2E release receipts → `qa-verify`.

## 1. Mode Router (Strict Progressive Disclosure)

Load **ONLY the 1–2 `references/*.md` files** matching the active job — never load the full tree upfront.

| User intent / security domain | Load ONLY these file(s) | Script / asset |
| :--- | :--- | :--- |
| **PQC migration, NIST IR 8547, CNSA 2.0, RFC 10024 TLS, OpenSSH 10.0+, CBOM** | `references/01-post-quantum-cryptography-and-cbom.md` | `scripts/security_static_scan.py --mode pqc --cbom` |
| **Argon2id, AEAD, HMAC/HKDF, constant-time, TLS 1.3, secrets lifecycle** | `references/02-applied-cryptography-and-secrets.md` | `scripts/security_static_scan.py --mode secrets` |
| **OWASP ASVS 5.0, API Top 10 (BOLA/BFLA/BOPLA), JWT/sessions, CSP3, logs** | `references/03-appsec-asvs5-and-api-hardening.md` | `scripts/security_static_scan.py --mode sinks` |
| **LLM & Agentic Top 10 (`ASI01`–`ASI10`), Lethal Trifecta, CaMeL, MCP security** | `references/04-ai-and-agentic-security.md` | `scripts/security_static_scan.py` |
| **GitHub Actions hardening, `tj-actions`/worm defense, OIDC, SLSA, SBOM/SLAs** | `references/05-supply-chain-and-cicd-hardening.md` | `scripts/security_static_scan.py --mode ci` |
| **SSRF/IMDSv2, container/microVM isolation, multi-tenant, STRIDE/Attack Trees** | `references/06-cloud-containers-ssrf-and-threat-modeling.md` | `assets/threat-model-template.md` |
| **Diagnose recurring anti-patterns or map a finding to its deterministic fix** | `references/07-failure-catalog.md` | `scripts/security_static_scan.py` |

**Deterministic Scanner (Python 3 stdlib, JSON stdout, exit `0` clean/warn, `1` blocking, `2` error):**
- `python3 scripts/security_static_scan.py <path> [--mode all|secrets|sinks|ci|pqc] [--cbom out.cdx.json] [--fail-on high|critical|medium|any]`
- Runs 20 high-precision rules (`SEC001`–`SEC020`) with strict secret redaction (`***REDACTED***`), Python `ast` sink/crypto inspection, GitHub Actions checks, and CycloneDX 1.6 CBOM generation.

## 2. Task & Invariant Lock

Before writing security code, configs, workflows, or threat models, **state 2 lines out loud**:
1. **Active Mode & Trust Boundary** (e.g., *PQC Edge Upgrade — external TLS 1.3 ingress* · *Agentic MCP Tooling — untrusted web content + private inbox*).
2. **Primary Invariant to Protect** (e.g., *Fail-closed tenant scoping on every query* · *Zero Shor-vulnerable KEX on >5-yr data* · *Lethal Trifecta severed*).

## 3. Universal Non-Negotiable Operating Laws

1. **Deterministic scan before prose.** Run `scripts/security_static_scan.py` on changed paths before claiming a slice is secure; verify findings with concrete evidence instead of guessing.
2. **Fail closed in code, OS, and network — never in prompts.** Authorization, tenant isolation, SSRF egress, and agent capability boundaries must be enforced outside the LLM and default-deny on error.
3. **Treat HNDL and NIST IR 8547 deadlines as live architecture constraints.** Prefer hybrid PQC KEX (`X25519MLKEM768` / `mlkem768x25519-sha256`), 256-bit AEAD (`AES-256-GCM` / `XChaCha20-Poly1305`), and variable-length crypto-agile envelopes; inventory all `nistQuantumSecurityLevel: 0` assets in a CBOM.
4. **Never log, commit, or echo raw secrets.** Report `file:line`, rule ID, and `***REDACTED***` only; treat any committed secret as permanently compromised and revoke before purging history.
5. **Break the Lethal Trifecta.** Never give one agent privilege tier simultaneous access to private data, untrusted content, and open external egress without CaMeL-style provenance separation and raw-argument human approval.
6. **Pin every build dependency and CI action by immutable digest.** Pin GitHub Actions to full 40-char commit SHAs, enforce `permissions: {}` and `persist-credentials: false`, pass `${{ github.event.* }}` only via `env:`, and use OIDC over static publish tokens.
7. **Validate at every boundary with strict allowlists.** Parameterize queries, encode outputs by exact sink context, pin DNS before SSRF egress, verify JWT `alg`/`nbf`/`exp`/`aud`/`typ`, and validate MCP tool manifests by SHA-256 hash.

## 4. Verification & Completion Gate (Anti-Rationalization)

- [ ] **Mechanical Gate:** `scripts/security_static_scan.py` executed on all touched paths with zero unresolved blocking findings (and `--cbom` exported when cryptography changed).
- [ ] **Boundary Proof:** Authz, SSRF, CI/CD, PQC handshake (`openssl s_client -groups X25519MLKEM768`), or agentic egress controls verified negatively (attack attempt fails closed) — never assumed from reading code.
- [ ] **Zero-Leak Hygiene:** Confirmed zero secrets, private keys, or unencoded untrusted inputs in diffs, logs, artifacts, or test fixtures.
