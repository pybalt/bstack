# AppSec: OWASP ASVS 5.0 & API Hardening

Use this reference when scoping OWASP ASVS 5.0 controls, preventing injection/smuggling/XSS, validating JWTs and sessions, configuring CSP Level 3, hardening logs and uploads, or defending OWASP API Security Top 10 endpoints.

> **Ownership Note:** This file owns concrete AppSec/ASVS 5.0 controls, token validation invariants, HTTP/web/API hardening, and log/file safety. For service-layer AuthZ architecture (RBAC/ABAC/ReBAC topology, Opaque Session vs JWT architecture selection), cross-link `backend`.

## 1. OWASP ASVS 5.0 Scoping Matrix (May 2025)

ASVS 5.0 restructures verification into **17 chapters** and **345 cumulative requirements** (not drop-in compatible with v4.0 mappings). Dedicated chapters now cover **Self-Contained Tokens (JWT)**, **OAuth & OIDC**, **Web Frontend Security**, **File Handling**, and mandatory upfront **Security Architecture Documentation**.

| Assurance Level | Cumulative Reqs | Target Application Class | Key Verification Posture |
| :--- | :---: | :--- | :--- |
| **L1** | **70** (~20%) | Low-sensitivity public apps & baseline defense | Stricter than v4 L1; **no longer purely black-box testable** (requires code/config inspection). |
| **L2** | **253** (+183) | Standard SaaS, multi-tenant B2B, PII, financial apps | **Default production engineering baseline.** Enforces full auth/session, token, API, logging, and architecture controls. |
| **L3** | **345** (+92) | Critical infrastructure, healthcare, high-value custody | High-assurance defense-in-depth, strict crypto-agility, multi-layer admin verification, formal supply-chain controls. |

## 2. Injection Prevention & Context-Aware Encoding (`ASVS V1.2`)

1. **Match Encoding to Exact Sink Context:** Untrusted data must be parameterized or encoded strictly for the destination parser — **HTML body, HTML attribute, CSS, URL, JavaScript, SQL (prepared statements only), OS command (argv array, never shell string), LDAP, XPath, LaTeX, regex, CSV, and spreadsheet formula**. Generic sanitization fails across parser boundaries.
2. **Safe URL Protocol Allowlist:** When building URLs dynamically (`href`, `src`, redirects, webhooks), parse with a strict URL parser and allowlist safe schemes (`https:`, `http:`, `mailto:`). **Explicitly ban `javascript:` and `data:` schemes.**
3. **CSV & Formula Injection Neutralization (`RFC 4180` Sec. 2.6 / 2.7):** Quote CSV fields containing commas, quotes, or newlines per RFC 4180 (doubling internal `"`), AND prefix any cell starting with spreadsheet formula triggers (`=`, `+`, `-`, `@`, `\t`, `\r`) with a leading single quote (`'`) so Excel/Sheets cannot execute formulas on export.

## 3. HTTP Message Structure & Request Smuggling (`ASVS V4.2`)

- **HTTP/1.x Ambiguity Rule (`RFC 2616` / `RFC 9112`):** If `Transfer-Encoding` is present on an HTTP/1.x message, `Content-Length` MUST be ignored; better yet, configure edge proxies and app servers to **reject** any request containing both headers or malformed/duplicate `Transfer-Encoding` headers (defeats CL.TE / TE.CL smuggling).
- **HTTP/2 and HTTP/3 Hard Rules:**
  - **NEVER send or accept `Transfer-Encoding`** in HTTP/2 or HTTP/3 messages (prevents HTTP/2-to-HTTP/1.1 downgrade smuggling and response splitting).
  - Receivers MUST verify that any `Content-Length` header exactly matches the total byte length of received `DATA` frames and reject mismatches.

## 4. Tokens (`V9.2`), Sessions (`V7.2`) & Auth Lifecycle (`V6.4`)

- **Self-Contained Token / JWT Hardening (`V9.2`, `sec/auth-jwt-alg-confusion`):**
  - Hardcode a single expected asymmetric algorithm allowlist (`EdDSA` or `ES256`; transition path `ML-DSA-65`). **BAN `alg: none`**, untrusted `jku`/`x5u`/`kid` key lookups, and HS256/RS256 key confusion (accepting an RSA public key as an HMAC secret).
  - Reject any token where verification time is outside **`nbf` <= now < `exp`**.
  - Validate **token type and purpose** (`typ`, `token_use` — reject ID or refresh tokens presented as access tokens).
  - Validate the **`aud` (audience)** claim against an **explicit service allowlist** (prevents cross-service token replay) alongside `iss`.
  - **OAuth 2.1:** Require **PKCE `S256`**, exact `redirect_uri` string matching (no wildcards/open redirects), `state` + `nonce`, and ban the Implicit and ROPC grants.
- **Session Management (`V7.2`):**
  - Session tokens MUST be verified by a trusted backend service, dynamically generated (never static API secrets), and carry **`>= 128 bits` of CSPRNG entropy** for reference tokens.
  - Store browser sessions exclusively in hardened cookies:
    `Set-Cookie: __Host-session=<opaque-128b>; HttpOnly; Secure; SameSite=Lax; Path=/`
    (omitting `Domain` binds `__Host-` strictly to the exact origin; **never store JWTs/sessions in `localStorage` or `sessionStorage`**).
- **Auth Factor Lifecycle & Recovery (`V6.4`):**
  - System-generated initial passwords and activation codes MUST expire after a short period and force rotation so they cannot become long-term credentials.
  - **Password hints and secret/security questions are PROHIBITED.**
  - **Password reset MUST NOT bypass MFA** — preserve enrolled second factors or enforce high-assurance out-of-band identity proofing for factor recovery.

## 5. Web Frontend Security & CSP Level 3 (`sec/web-xss-csp-unsafe`)

Use strict **nonce-based CSP Level 3** instead of brittle domain allowlists (CDN/JSONP gadgets bypass domain lists):

```http
Content-Security-Policy: default-src 'self'; script-src 'nonce-<128b-csprng-per-response>' 'strict-dynamic'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'
Strict-Transport-Security: max-age=63072000; includeSubDomains; preload
X-Content-Type-Options: nosniff
Referrer-Policy: strict-origin-when-cross-origin
```

- Generate a fresh `>= 128-bit` CSPRNG nonce on every HTTP response; never cache pages containing nonces across users.
- **BAN `'unsafe-inline'`, `'unsafe-eval'`, wildcard `*` script hosts**, `innerHTML`, and unsanitized `dangerouslySetInnerHTML`.

## 6. OWASP API Security Top 10 Enforcement Matrix

| ID | Vulnerability | Deterministic Control |
| :--- | :--- | :--- |
| **`API1`** | **Broken Object Level AuthZ (BOLA)** | Scope every DB query by authenticated principal/tenant (`WHERE id = $1 AND tenant_id = $2`); never trust client-supplied IDs alone (`sec/api-bola-bfla`). |
| **`API2`** | **Broken Authentication** | Enforce Argon2id, MFA, rate limits, strict JWT `alg`/`nbf`/`exp`/`aud`/`typ` checks, and short TTLs (5–15 min access + rotating opaque refresh). |
| **`API3`** | **Broken Object Property Level AuthZ (BOPLA)** | Use explicit strict **input DTO allowlists** (reject unknown fields like `role`, `is_admin`, `balance`) and **output DTO serializers** (never dump raw ORM models) (`sec/api-bopla-mass-assign`). |
| **`API4`** | **Unrestricted Resource Consumption** | Enforce pagination caps, payload size limits, per-tenant rate limits/quotas, and query timeouts. |
| **`API5`** | **Broken Function Level AuthZ (BFLA)** | Deny-by-default centralized authorization middleware per route/verb + automated negative authz tests verifying non-admins get `403`. |
| **`API6`** | **Sensitive Business Flow Abuse (`ASVS V2.4`)** | Anti-automation controls (bot defense, velocity caps, per-account quotas) AND **realistic human timing checks** to block rapid automated submissions. |
| **`API7`** | **SSRF** | IMDSv2 hop=1 + DNS-pinned IP validation + disable redirects + egress allowlist *(see `references/06-cloud-containers-ssrf-and-threat-modeling.md`)*. |
| **`API8`** | **Security Misconfiguration (`ASVS V13.4`)** | Disable debug modes, stack traces, directory listings, and remove/block `.git/` / source-control metadata in production. |
| **`API9`** | **Improper Inventory Management** | Maintain machine-readable OpenAPI inventory; retire deprecated/shadow API versions with hard sunset dates. |
| **`API10`** | **Unsafe Consumption of APIs** | Validate, size-limit, and sanitize third-party API responses identically to untrusted user input; enforce strict TLS + timeouts. |

## 7. Anti-Automation, File Handling, Logs & Media Controls

- **Resource-Demanding Functionality (`ASVS V15.1`):** Identify and document heavy endpoints (exports, PDF/image rendering, LLM calls, complex searches) and isolate them behind **asynchronous queues, worker pools, and explicit concurrency caps** to prevent availability collapse.
- **Safe File Uploads:** Validate file type by inspecting **magic bytes** (not filename/MIME header), enforce strict byte limits, store under a random CSPRNG key in a non-executable object bucket, and serve downloads from a **separate sandboxed origin/domain** with `Content-Disposition: attachment` and `X-Content-Type-Options: nosniff`.
- **Log Protection (`ASVS V16.4`):**
  1. **Encode all untrusted values before logging** (strip/escape `\r`, `\n`, ANSI control sequences, or serialize exclusively via structured JSON encoders) to defeat log injection and forging.
  2. Enforce strict access controls and tamper-evident integrity checks on log streams.
  3. **Ship logs to a logically separate system** (SIEM / append-only object store) so compromising an app host cannot erase or alter audit evidence.
- **Real-Time Media (`ASVS V17.2`):** Manage DTLS certificate keys under a documented cryptographic key policy, restrict media servers to approved DTLS cipher suites and secure **DTLS-SRTP** protection profiles, and enforce **SRTP authentication** to prevent RTP packet injection.
