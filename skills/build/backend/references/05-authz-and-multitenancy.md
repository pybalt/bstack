# 05 — Service-Layer AuthN, AuthZ, DPoP & Multi-Tenancy

> Application-layer authentication, token hardening, authorization topology, and tenant isolation invariants grounded in OAuth 2.1, RFC 9700, RFC 9449, and RFC 8725. Cross-link to `security` for deep cryptography (PQC / ML-DSA-65 crypto-agility, CBOM, Argon2id tuning, ASVS 5.0 audits, KMS/secrets rotation, and STRIDE threat modeling).

---

## 1. Session & Token Topology: Opaque Sessions vs. Short-Lived JWTs

Select token format by revocation and client topology, never by hype:

| Workload Topology | Recommended Mechanism | Mandatory Invariants |
| :--- | :--- | :--- |
| **First-party browser SaaS needing instant logout/revocation** | **Opaque high-entropy Session ID** stored in Redis/DB | Cookie flags: `HttpOnly; Secure; SameSite=Lax; Path=/`; regenerate session ID on login/privilege change; instant delete on logout/compromise |
| **Multi-service APIs, mobile/SPA, third-party integrations** | **Asymmetric JWT (`EdDSA`, `ES256`, or `PS256`; `RS256` legacy-compat only)** | Access token TTL **`5–15 min`**; **Refresh Token Rotation + Reuse Detection**; never share symmetric `HS256` secrets across distinct verifiers |

### Refresh Token Rotation & Family Reuse Revocation
1. Store refresh tokens hashed (SHA-256) in DB keyed by `(family_id, token_id, status[active|rotated|revoked])`.
2. On `/oauth/token` refresh, atomically mark the presented token `rotated` and issue a new refresh token in the same `family_id`.
3. **Reuse Detection Law:** If a client presents an already-`rotated` refresh token, treat the family as stolen — **immediately revoke ALL tokens in `family_id`** and force full re-authentication.

---

## 2. OAuth 2.1 & RFC 9700 Security Best Current Practice

- **PKCE Mandatory Everywhere:** Authorization servers MUST enforce PKCE (`S256`) for ALL authorization code flows (public and confidential clients) — enforce PKCE **even if the client omits `code_challenge`** (reject unchallenged requests).
- **Deprecated Flows Banned:** Remove Implicit (`response_type=token`) and Resource Owner Password Credentials (ROPC) grants completely; enforce **exact string match** on `redirect_uri` (no wildcard prefixes).
- **`state` Validation Mandatory (CSRF & Access Token Injection):** Do **not** rely on PKCE alone for CSRF protection. Bind and verify a cryptographically random `state` parameter tied to the user's browser session to defeat both CSRF and **access token injection** (where an attacker swaps a legitimate authorization response with a stolen token).
- **Sender-Constrained Tokens:** For high-value or privileged APIs, bind access tokens to client cryptographic keys via **mTLS** or **OAuth 2.0 DPoP (RFC 9449)** so stolen bearer tokens are useless off-device.

---

## 3. RFC 9449 — OAuth 2.0 DPoP (Demonstrating Proof-of-Possession)

DPoP binds tokens to an asymmetric client key pair without requiring client certificates:

1. **Per-Request Unique Proof:** Clients MUST generate a **fresh, unique DPoP proof JWT** (`typ: "dpop+jwt"`) for every HTTP request containing `htm` (method), `htu` (URI without query/fragment), `jti` (unique ID), `iat`, and `ath` (SHA-256 hash of access token on resource server calls).
2. **Proof Alone Is Insufficient:** A valid DPoP proof signature proves key possession only — the resource server MUST ALSO verify the bound access token AND confirm the DPoP proof's public key JWK Thumbprint exactly matches the token's `cnf.jkt` claim (reject on mismatch).
3. **Authorization Server Enforcement:**
   - When `dpop_bound_access_tokens` is enabled for a client, the AS **MUST reject** any token request missing a valid `DPoP` header.
   - In Pushed Authorization Requests (PAR), if both `dpop_jkt` parameter and `DPoP` header are supplied simultaneously, the AS **MUST reject** the request if `dpop_jkt` does not match the public key thumbprint in the `DPoP` header.
4. **`iat` Pre-Generation Attack & `DPoP-Nonce`:** An attacker with temporary client access (e.g., transient XSS) can pre-sign future-dated (`iat`) DPoP proofs for later replay.
   - **Fix:** Issue rotating server-side nonces via response header `DPoP-Nonce: <fresh_nonce>`. When a nonce is missing or expired, the **Authorization Server token endpoint (RFC 9449 §8)** returns `HTTP 400 Bad Request` with JSON body `{"error": "use_dpop_nonce"}` + `DPoP-Nonce`, whereas a **Resource Server (RFC 9449 §9)** returns `HTTP 401 Unauthorized` with `WWW-Authenticate: DPoP error="use_dpop_nonce"` + `DPoP-Nonce`. Clients retry once embedding `"nonce": "<fresh_nonce>"` in the DPoP proof.
   - **Rule:** Deployments without server-issued DPoP nonces MUST NOT issue long-lived DPoP-bound tokens.

---

## 4. RFC 8725 — JWT Cryptographic & Header Hardening

Every JWT verification layer MUST enforce these six invariants:

1. **Caller-Specified `alg` Allowlist:** Verification code MUST pass an explicit algorithm allowlist preferring `EdDSA`, `ES256`, or `PS256` (treat `RS256` / RSASSA-PKCS1-v1_5 as legacy-compat only) and reject unsupported or header-driven algorithms — blocks `alg: none` and asymmetric-to-`HS256` key-confusion attacks.
2. **One Key, Exactly One Algorithm:** Bind every signing/verification key to **one** algorithm; reject any operation attempting to use a key under a different algorithm.
3. **Sanitize `kid` Header (Injection Prevention):** Never pass untrusted `kid` header values directly into SQL queries, LDAP lookups, or filesystem paths. Validate against a strict allowlist regex (e.g., `^[a-zA-Z0-9_-]{1,64}$`) and resolve solely via an in-memory JWKS dictionary map.
4. **Block `jku` / `x5u` SSRF:** Do not dynamically fetch JWKS/certificates from untrusted `jku` or `x5u` token headers. If external key discovery is required, match URLs strictly against a pinned origin allowlist, enforce HTTPS with RFC 6125 verification, and **never attach cookies or internal credentials**.
5. **No Compression Before Encryption (JWE):** Compressing plaintext prior to JWE encryption leaks plaintext length and content via ciphertext size (CRIME/BREACH class); disable compression (`zip`) on encrypted JWTs carrying secrets.
6. **Strict Claim Validation:** Always verify `iss`, `aud`, `exp`, `nbf`, and explicit `typ` (e.g., `at+jwt` vs `dpop+jwt`) to prevent cross-type JWT substitution.

```python
# Python (PyJWT) — strict RFC 8725 verification
import re, jwt

KID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

def verify_access_token(token: str, key_map: dict[str, tuple[str, object]], expected_iss: str, expected_aud: str) -> dict:
    header = jwt.get_unverified_header(token)
    if header.get("typ") != "at+jwt":
        raise jwt.InvalidTokenError("Unexpected token typ")
    kid = header.get("kid")
    if not isinstance(kid, str) or not KID_RE.match(kid) or kid not in key_map:
        raise jwt.InvalidTokenError("Unknown or invalid kid")
    pinned_alg, public_key = key_map[kid]  # 1-key-1-alg binding
    return jwt.decode(
        token,
        public_key,
        algorithms=[pinned_alg],
        issuer=expected_iss,
        audience=expected_aud,
        options={"require": ["exp", "iat", "sub", "iss", "aud", "tenant_id"]},
    )
```

---

## 5. Authorization Boundaries (RBAC / ABAC / ReBAC)

- **Escalate model only when access geometry demands it:** Keep flat org roles in RBAC, contextual/plan/IP predicates in declarative ABAC (OPA/Cedar), and nested folder/doc inheritance or per-object sharing in a ReBAC tuple store (Zanzibar / OpenFGA / SpiceDB).
- **Token-Bloat & Revocation Law:** Never encode per-object grants or ReBAC inheritance trees into flat JWT `permissions` arrays — it bloats every HTTP header, breaks instant sharing revocation, and drifts out of sync with resource ACLs immediately.

---

## 6. Multi-Tenant Isolation (Repository Layer + PostgreSQL RLS)

**Zero-Trust Tenant Rule:** NEVER trust a `tenant_id` supplied in a URL path, query string, or JSON body for authorization. Extract `tenant_id` exclusively from the verified session or JWT claim.

### Defense-in-Depth (Two Mandatory Layers)
1. **Tenant-Scoped Repository Boundary:** Every repository constructor or method takes an authenticated `TenantContext` and binds `WHERE tenant_id = $auth_tenant` on every `SELECT`, `UPDATE`, and `DELETE`.
2. **PostgreSQL Row-Level Security (PgBouncer Transaction-Mode Safe):**
   ```sql
   ALTER TABLE invoices ENABLE ROW LEVEL SECURITY;
   ALTER TABLE invoices FORCE ROW LEVEL SECURITY;

   CREATE POLICY tenant_isolation ON invoices
       USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
       WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
   ```
   Inside each transaction (safe with PgBouncer `pool_mode = transaction` because `SET LOCAL` auto-resets on `COMMIT`/`ROLLBACK`):
   ```sql
   BEGIN;
   SELECT set_config('app.current_tenant_id', $1, true); -- true == SET LOCAL
   SELECT id, total_cents FROM invoices WHERE id = $2;
   COMMIT;
   ```
   - Ensure the application database role is **not** a `SUPERUSER` and does **not** have `BYPASSRLS`.

> **Cross-Link (`security`):** Delegate post-quantum cryptography (PQC / ML-DSA-65 / crypto-agility), Cryptographic Bill of Materials (CBOM), Argon2id password hashing parameters, OWASP ASVS 5.0 full compliance audits, and KMS key-management architecture to the `security` skill.
