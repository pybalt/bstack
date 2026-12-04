# 02 — API Contracts, HTTP Semantics, Idempotency & Webhooks

> Authoritative rules for OpenAPI 3.1, RFC 9457 Problem Details, RFC 9110 HTTP semantics, AIP-158 cursor pagination, optimistic concurrency (`ETag`/`If-Match`), IETF `Idempotency-Key`, and Standard Webhooks. Validate specs with `scripts/openapi_contract_lint.py` and start from `assets/openapi-problem-starter.yaml`.

---

## 1. OpenAPI 3.1 & JSON Schema Draft 2020-12

OpenAPI 3.1 is 100% aligned with **JSON Schema Draft 2020-12**. Enforce these invariants across every spec:
- **Ban legacy `nullable` (`true` and `false`):** OpenAPI 3.0's `nullable` keyword is invalid in 3.1. Always express nullability with type arrays: `type: ["string", "null"]` (enforced by `OAS002`).
- **Bound untrusted inputs:** Specify `maxLength`, `maxItems`, `minimum`/`maximum`, and `additionalProperties: false` (or `unevaluatedProperties: false`) on request schemas to block memory/CPU payload DoS.
- **First-class Webhooks:** Declare outbound event schemas under the top-level OpenAPI 3.1 `webhooks:` object so consumers can generate typed verifiers.
- **Versioning & Additive Evolution (AIP-185 / AIP-180):** Namespace major versions in the path (`/v1/...`, `/v2beta/...`). Within a major version, changes MUST be strictly additive: never remove paths/methods, remove response properties, add new `required` request fields/parameters, or narrow request enums/types (gated by `openapi_contract_lint.py --baseline` and `oasdiff`).

---

## 2. RFC 9457 Problem Details (`application/problem+json`)

HTTP status codes alone lack machine-readable specificity for API consumers. Standardize every `4xx`/`5xx` error on **RFC 9457** (supersedes RFC 7807) using media type `application/problem+json`.

### Mandatory Invariants
1. **Standard Members:** `type` (stable URI identifying error class), `title` (human-readable summary invariant across instances of `type`), `status` (integer), `detail` (instance-specific explanation), `instance` (URI for this occurrence) + typed extensions (`errors[]`, `trace_id`).
2. **Status Agreement:** The JSON `status` member MUST exactly equal the HTTP response status code (prevents intermediary/proxy ambiguity).
3. **Negotiation Freedom:** An API may return `application/problem+json` even when the client did not list it in `Accept`.
4. **Priority on Multi-Error:** When multiple unrelated problems occur simultaneously, prioritize and return the most urgent/actionable problem type.
5. **Reuse Generic Codes:** Do not invent custom problem types for standard semantics like `403 Forbidden` or `404 Not Found` unless the client needs distinct programmatic recovery behavior; when defining a new custom `type`, document its URI, `title`, and `status`.
6. **Zero Internal Leakage:** Problem details are **not** debugging dumps — NEVER expose stack traces, SQL fragments, internal file paths, or links pointing to internal diagnostics.

```python
# FastAPI RFC 9457 exception handler
from fastapi import Request
from fastapi.responses import JSONResponse

def problem_response(status: int, ptype: str, title: str, detail: str, request: Request, **ext):
    body = {
        "type": ptype,
        "title": title,
        "status": status,
        "detail": detail,
        "instance": str(request.url.path),
        **ext,
    }
    return JSONResponse(status_code=status, content=body, media_type="application/problem+json")
```

```typescript
// Fastify RFC 9457 error serializer
reply
  .code(status)
  .type('application/problem+json')
  .send({ type: ptype, title, status, detail, instance: req.url, trace_id: req.id });
```

---

## 3. RFC 9110 HTTP Semantics & Protocol Hardening

### Method Safety, Idempotency & Retry Law
| Method | Safe | Idempotent | Semantics & Retry Rule |
| :--- | :--- | :--- | :--- |
| `GET`, `HEAD`, `OPTIONS`, `TRACE` | Yes | Yes | Auto-retry on connection drop before response; safe for hedged reads |
| `PUT` | No | Yes | Payload represents target resource's **complete desired state** post-success; safe to retry on connection drop |
| `DELETE` | No | Yes | Safe to retry on connection drop |
| `POST` | No | **No** | Payload represents data to be processed by target; **NEVER auto-retry** unless original status is verified or guarded by `Idempotency-Key` |
| `PATCH` | No | **No** (unless keyed/conditional) | Guard with `If-Match` ETag or `Idempotency-Key` |

- **Partial Failure Revision Check:** On partial failure against versioned resources, query the current resource revision before reverting or retrying mutations.
- **`200 OK` Representation:** Content MUST accurately reflect the current resource state after the operation completes.

### Status Code & Header Invariants
- **`416 Range Not Satisfiable` & `Content-Range`:** Every `416` response MUST include `Content-Range: bytes */<complete-length>` revealing current representation length. `Content-Range` is ONLY meaningful on `206` and `416` — omit it on all other statuses.
- **`501 Not Implemented`:** Heuristically cacheable by default unless disallowed by explicit `Cache-Control` headers.
- **`503 Service Unavailable`:** Indicates temporary overload or maintenance — emit `Retry-After` (delta seconds or HTTP-date) to guide client backoff.
- **`504 Gateway Timeout`:** Signals upstream server missed deadline — enforce bounded upstream timeouts.
- **`Content-Type` Singleton Law (RFC 9110 §8.3):** `Content-Type` is a **singleton** field. Strict servers and gateways SHOULD reject duplicate or conflicting `Content-Type` headers with `400 Bad Request` — RFC 9110 §8.3 explicitly warns against lenient "take last" parsing because differing intermediary/origin interpretations enable MIME-confusion and request-smuggling attacks. If absent/unknown on a payload-bearing message, treat the representation as `application/octet-stream`.
- **Minimize Fingerprint & Waste Headers:** Do **not** send `Accept-Charset` (UTF-8 is ubiquitous; sending it wastes bandwidth and enables fingerprinting). Keep `Server` headers minimal (most significant product first; omit granular sub-product versions).
- **Connection Options & ABNF Strictness:** Ignore hop-by-hop fields lacking a matching option in `Connection`; register new connection option names in the HTTP Field Name Registry. Never emit protocol elements violating ABNF grammar or role-specific syntax; never interpolate untrusted request data into instruction contexts (validate against fixed allowlists or encode strictly).
- **TLS Service Identity (RFC 9110 §4.3.5 / RFC 6125):** Clients establishing HTTPS connections MUST verify server certificates against target URI origin using **`DNS-ID`** (hostnames) or **`IP-ID`** (literal IP addresses) — **MUST NOT fall back to deprecated `CN-ID`**.

---

## 4. Optimistic Concurrency (`ETag` + `If-Match`)

Prevent silent lost updates on concurrent `PUT`/`PATCH`/`DELETE` mutations without holding long DB locks:
1. Return strong `ETag: "v12"` (derived from monotonic version column or row hash) on `GET` and write responses.
2. Require `If-Match: "v12"` on mutating endpoints.
3. Update atomically with predicate: `UPDATE orders SET ..., version = version + 1 WHERE id = $1 AND tenant_id = $2 AND version = $3 RETURNING *`.
4. **Status Mapping (RFC 9110 §13 + RFC 6585):**
   - Missing required `If-Match` -> **`428 Precondition Required`** (`application/problem+json`).
   - Zero rows matched because version advanced -> **`412 Precondition Failed`**.

---

## 5. AIP-158 Opaque Keyset Pagination

**Ban `LIMIT/OFFSET` on mutable lists or deep collections (`> 1,000` rows):** `OFFSET 100000` forces PostgreSQL to scan and discard 100,000 rows ($O(N)$), and concurrent inserts/deletes cause skipped or duplicated rows across pages.

### Pattern
- Order deterministically by `(sort_col DESC, unique_tiebreaker_id DESC)` backed by a matching composite index.
- Encode the last row's `(sort_col, id)` cursor as an **opaque base64url** `page_token` (signed/HMAC-checked if cursor fields are sensitive).
- Query `LIMIT :page_size + 1` to determine whether `next_page_token` exists without running an expensive `COUNT(*)`.

```sql
-- Backing index: CREATE INDEX CONCURRENTLY idx_orders_tenant_created ON orders (tenant_id, created_at DESC, id DESC);
SELECT id, created_at, amount_cents, status
FROM orders
WHERE tenant_id = $1
  AND ($2::timestamptz IS NULL OR (created_at, id) < ($2::timestamptz, $3::uuid))
ORDER BY created_at DESC, id DESC
LIMIT $4 + 1;
```
- **Narrow Exception:** Small static admin tables (`< 1,000` rows) requiring arbitrary page jumps may use `LIMIT/OFFSET` with a hard ceiling (`offset <= 10_000`).

---

## 6. Atomic `Idempotency-Key` (IETF Draft Pattern)

Every mutating `POST` (payments, orders, transfers, provisioning) MUST require an `Idempotency-Key` header (UUIDv4, or body `request_id` per AIP-155) persisted with **TTL >= 24 hours**.

### Deterministic State Machine & HTTP Status Codes
| Condition | Required HTTP Response |
| :--- | :--- |
| Required `Idempotency-Key` missing or malformed | **`400 Bad Request`** (`application/problem+json`) |
| Key exists with `status = 'in_progress'` (concurrent duplicate) | **`409 Conflict`** (client retries with backoff) |
| Key exists with **different** SHA-256 `(method, path, canonical_body)` hash | **`422 Unprocessable Content`** (reject key reuse across distinct payloads) |
| Key exists with `status = 'completed'` and matching hash | Replay stored `response_status` and `response_body` verbatim without re-executing side effects |

```sql
CREATE TABLE idempotency_keys (
    tenant_id       UUID        NOT NULL,
    idempotency_key TEXT        NOT NULL,
    request_sha256  CHAR(64)    NOT NULL,
    status          TEXT        NOT NULL CHECK (status IN ('in_progress', 'completed')),
    response_status INT,
    response_body   JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at      TIMESTAMPTZ NOT NULL DEFAULT now() + INTERVAL '24 hours',
    PRIMARY KEY (tenant_id, idempotency_key)
);
```
- **Atomicity Law:** Acquire the key via `INSERT INTO idempotency_keys (...) VALUES (...) ON CONFLICT DO NOTHING RETURNING 1` inside the **same DB transaction** as the domain write (for pure DB mutations), or commit the `'in_progress'` lock row first, run the single external payment/provider call with the same upstream idempotency key, then finalize `'completed'` + response snapshot.

---

## 7. Standard Webhooks: Raw-Byte HMAC, Skew Guard & Dedupe

Webhook consumers fail catastrophically when they verify re-serialized JSON, skip replay windows, or execute side effects synchronously before deduplicating.

### Five Non-Negotiable Consumer Invariants
1. **Capture raw unparsed bytes BEFORE JSON parsing:** Re-serializing parsed JSON alters key order/whitespace and breaks signatures.
2. **Enforce timestamp skew `<= 300 seconds`:** Reject `abs(now - webhook_timestamp) > 300` (never set tolerance to `0` or disable it).
3. **Constant-time HMAC-SHA256 over `${webhook-id}.${webhook-timestamp}.${raw_body}`:** Compare signatures using `hmac.compare_digest` (Python) or `crypto.timingSafeEqual` (Node/Go) — NEVER `==`. Iterate all space-delimited `v1,<b64>` signatures in `webhook-signature` to support zero-downtime secret rotation.
4. **Deduplicate BEFORE side effects:** Insert `(provider, webhook_id)` into a `UNIQUE(provider, event_id)` table (`INSERT ... ON CONFLICT DO NOTHING RETURNING 1`); if conflict, return `200 OK` immediately.
5. **Acknowledge fast (`< 3s`):** Persist the verified event into a queue/outbox and return `2xx`; process slow business logic asynchronously so providers do not timeout-retry storms.

```python
import base64, hashlib, hmac, time

def verify_standard_webhook(raw_body: bytes, headers: dict, secrets_b64: list[str], max_skew_s: int = 300) -> str:
    wid = headers.get("webhook-id", "")
    ts_str = headers.get("webhook-timestamp", "")
    sig_header = headers.get("webhook-signature", "")
    if not (wid and ts_str and sig_header):
        raise ValueError("Missing Standard Webhooks headers")
    ts = int(ts_str)
    if abs(int(time.time()) - ts) > max_skew_s:
        raise ValueError("Webhook timestamp outside replay window")

    signed_payload = f"{wid}.{ts_str}.".encode("utf-8") + raw_body
    provided_sigs = [part.split(",", 1)[1] for part in sig_header.split() if part.startswith("v1,")]
    for secret_b64 in secrets_b64:
        # Strip any provider prefix (e.g., "<prefix>_<base64>") before decoding
        raw_b64 = secret_b64.rsplit("_", 1)[-1]
        key = base64.b64decode(raw_b64)
        expected = base64.b64encode(hmac.new(key, signed_payload, hashlib.sha256).digest()).decode("ascii")
        if any(hmac.compare_digest(expected, cand) for cand in provided_sigs):
            return wid
    raise ValueError("Invalid webhook signature")
```
