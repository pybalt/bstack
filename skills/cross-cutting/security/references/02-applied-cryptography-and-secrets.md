# Applied Cryptography & Secrets Lifecycle

Use this reference when choosing password hashes, authenticated encryption (AEAD), MACs/KDFs, digital signatures, TLS 1.3 behavior, CSPRNG token entropy, or managing secrets across code, runtime, and git.

> **Composition Rule:** Never roll custom cryptographic primitives or ad-hoc modes. Compose misuse-resistant high-level APIs (`libsodium`/`NaCl`, Tink, `cryptography`, WebCrypto, Go stdlib) using industry-validated implementations (OWASP ASVS 5.0 `V11.2`).

## 1. Canonical 2026 Primitive Matrix

| Use Case | Approved Primitive & Exact Parameters | Mandatory Bans & Hard Limits |
| :--- | :--- | :--- |
| **Password Hashing** | **Argon2id** — OWASP baseline min: **`m >= 19 MiB` (`19,456 KiB`), `t >= 2`, `p = 1`** (high-security: `m = 64 MiB, t = 3, p = 1`; alt: `46 MiB, t = 1`), **128-bit CSPRNG salt** + optional KMS pepper. Fallbacks: `scrypt` (`N=2^17, r=8, p=1`), `bcrypt` (cost `>= 10`, beware **72-byte password truncation**), `PBKDF2-HMAC-SHA256` (`>= 600,000` iters, FIPS-140 compliance only). | **BAN** MD5, SHA-1, unsalted/fast SHA-256, plaintext, reversible encryption for user passwords. |
| **Authenticated Encryption (AEAD)** | **`AES-256-GCM`** (96-bit unique nonce) or misuse-resistant **`AES-256-GCM-SIV`** / **`XChaCha20-Poly1305`** (192-bit random nonce, safe against random-nonce collisions). | **BAN** `ECB`, unauthenticated `CBC`/`CTR` (padding & bit-flip oracles), Encrypt-and-MAC (tag leaks plaintext info), `AES-128` for new long-lived data. **NIST SP 800-38D hard limit:** `<= 2^32` random-nonce messages per `AES-GCM` key — rotate DEK well before limit. |
| **MACs & Key Derivation** | **`HMAC-SHA256` / `HMAC-SHA384`** or **`KMAC`** (**`>= 128-bit` auth tags**, `>= 256-bit` HMAC key); **`HKDF-SHA256` / `HKDF-SHA384`** with explicit domain-separated `info` string. | **BAN** `==` / non-constant-time tag comparisons, `SHA256(key || msg)` (length-extension attack), reusing the same key for encryption and MAC. |
| **Hashing & Truncation** | **`SHA-256`** (128-bit classical collision / 256-bit preimage) or **`SHA-384` / `SHA-512` / `SHA3-384/512`** (CNSA 2.0 & Grover-widened). | **Truncation bounds:** NEVER truncate below **256 bits** for collision resistance (birthday bound hits 50% at $2^{N/2}$) or below **128 bits** for preimage / second-preimage resistance. |
| **Digital Signatures** | **Transition target:** `ML-DSA-65` / `ML-DSA-87` (FIPS 204) or hybrid classical + ML-DSA. **Legacy classical (only with NIST IR 8547 migration ticket):** `Ed25519` (`EdDSA`, RFC 8032), `ECDSA P-256/P-384` (`ES256`/`ES384`), or `RSA-PSS` (`PS256`, `>= 3072-bit`, `e = 65537`). | **Hard BAN:** `RSAES-PKCS1-v1_5` encryption (Bleichenbacher padding oracle), RSA `< 2048` bits, SHA-1 signatures, and assuming raw signatures are non-malleable. **Legacy-compat only:** `RSASSA-PKCS1-v1_5` (`RS256` signatures) — avoid for new systems; prefer `EdDSA`/`ES256`/`PS256` or ML-DSA hybrid. |
| **Randomness & Reference Tokens** | OS CSPRNG only (`os.urandom`, `secrets.token_bytes`, `crypto.randomBytes`). Dynamic reference/session tokens MUST carry **`>= 128 bits` of entropy** (ASVS 5.0 `V7.2`). | **BAN** `random`, `Math.random()`, timestamp/UUIDv1 seeds, static API/session secrets, or disclosing raw RNG outputs. |

## 2. Critical Cryptographic Invariants

### Nonce Uniqueness (`sec/crypto-gcm-nonce-reuse`)
- Every nonce $N$ MUST be unique per key $K$ across the entire lifetime of $K$ (including across VM snapshots, container clones, and process restarts).
- Reusing a single 96-bit nonce in `AES-GCM` (or `ChaCha20-Poly1305`) lets an attacker XOR ciphertexts to recover plaintexts AND recover the polynomial authentication key to forge arbitrary messages.
- If you cannot guarantee strict monotonic counters or rotation below $2^{32}$ random-nonce encryptions, default to **`XChaCha20-Poly1305`** (192-bit random nonce) or **`AES-256-GCM-SIV`** (nonce-misuse resistant).

### Constant-Time Execution & Comparison
- Never branch on secret bits, secret array indexes, or secret-dependent division instructions (prevents timing and cache side channels).
- Always compare authentication tags, password digests, CSRF tokens, and API secrets in constant time (`hmac.compare_digest` in Python, `crypto.timingSafeEqual` in Node/TS, `subtle.ConstantTimeCompare` in Go) using branchless XOR/OR accumulation.
- Remember: **bit security is an upper bound** — wrapping a 128-bit key inside a larger algorithm still caps overall classical security at `<= 128` bits.

### Signature Malleability & Curve Hygiene
- Standard signature schemes (e.g., ECDSA $(r, s)$ vs $(r, -s \bmod n)$ and non-strict Ed25519 verifiers) can be **malleable**: an attacker can construct a second valid signature for the same message without the private key.
- **Rule:** Never use a raw signature as a deduplication key, transaction hash, or unique identifier. Enforce **SUF-CMA** / canonical verification (**RFC 8032** strict decoding) and hash the canonical signed payload instead.
- Validate elliptic curve points are on the curve and outside small-order subgroups; rely on vetted libraries (`X25519` / `Ed25519` / FIPS-validated `P-256/P-384`).

### TLS 1.3 Operational Rules
- **Forward Secrecy:** Ephemeral key exchange in TLS 1.3 protects *past* sessions if long-term identity/signing keys are later compromised (while leaking one session's ephemeral secret compromises only that session, never past or future sessions).
- **Anti-Replay Nonces:** TLS 1.3 sequence-derived nonces stop replay and reordering; any mismatch fails AEAD decryption and terminates the connection.
- **0-RTT Early Data (PSK) Hazard:** TLS 1.3 0-RTT early data is **replayable** by network attackers. Enable 0-RTT **ONLY** for strictly idempotent `GET` requests with zero state-mutating or non-idempotent side effects; disable 0-RTT on all `POST`/`PUT`/`DELETE`/auth/payment endpoints.
- **CRIME Compression Ban & Record Padding:** TLS 1.3 removes optional TLS data compression to eliminate **CRIME** length-oracle attacks (never re-introduce compression over secrets + attacker-controlled input at HTTP layer either). Use TLS 1.3 record padding (random zero bytes before encryption) when message length itself leaks sensitive metadata.
- **Protocol Floor:** Enforce TLS 1.3 (or TLS 1.2+ with AEAD-only ECDHE if legacy interop is documented); **ban SSLv3, TLS 1.0, TLS 1.1, RSA KEX, RC4, 3DES, and CBC ciphers**.

### Threshold Custody & Out-of-Band Fingerprints
- Where a single private key creates an unacceptable single point of failure (CA root, treasury, release signing), use **Distributed Key Generation (DKG)** and **threshold / multi-signature** approval so no single host holds the complete secret key.
- When verifying peer identity fingerprints out-of-band, hash the identity public key prefixed with the canonical username/identifier; avoid relying solely on short 6-digit Short Authentication Strings (`< 20` bits), which elevate second-preimage MITM risk without secondary channel binding.

### Formal Verification for Custom Protocols
- If you must design or extend a cryptographic protocol state machine (custom handshake, E2EE ratchet, key-exchange combiner), model and verify its security properties before shipping using **Tamarin** or **ProVerif** (or **Verifpal** when trading formal soundness for fast iterative modeling), and **Coq** / **CryptoVerif** for primitive security proofs.

## 3. Copy-Ready Hardened Recipes

```python
# Python: Argon2id + AES-256-GCM (unique 96-bit CSPRNG nonce) + HKDF + constant-time HMAC
import hashlib
import hmac
import os
from argon2 import PasswordHasher, Type
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ph = PasswordHasher(
    time_cost=2, memory_cost=19456, parallelism=1, hash_len=32, salt_len=16, type=Type.ID
)

def derive_subkey(master_key: bytes, salt: bytes, purpose: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA384(), length=32, salt=salt, info=purpose).derive(master_key)

def seal_aead(dek_32b: bytes, plaintext: bytes, aad: bytes) -> tuple[bytes, bytes]:
    nonce = os.urandom(12)  # Rotate DEK well before 2^32 messages (NIST SP 800-38D)
    return nonce, AESGCM(dek_32b).encrypt(nonce, plaintext, aad)

def verify_mac(mac_key: bytes, payload: bytes, expected_tag: bytes) -> bool:
    computed = hmac.new(mac_key, payload, hashlib.sha384).digest()
    return hmac.compare_digest(computed, expected_tag)
```

```typescript
// TypeScript / Node 20+: AES-256-GCM + HKDF-SHA384 + timingSafeEqual
import { createCipheriv, createHmac, hkdfSync, randomBytes, timingSafeEqual } from "node:crypto";

export function deriveSubkey(masterKey: Buffer, salt: Buffer, info: string): Buffer {
  return Buffer.from(hkdfSync("sha384", masterKey, salt, Buffer.from(info, "utf8"), 32));
}

export function sealAead(dek32b: Buffer, plaintext: Buffer, aad: Buffer) {
  const nonce = randomBytes(12); // Rotate DEK well before 2^32 messages
  const cipher = createCipheriv("aes-256-gcm", dek32b, nonce);
  cipher.setAAD(aad);
  const ciphertext = Buffer.concat([cipher.update(plaintext), cipher.final()]);
  return { nonce, ciphertext, tag: cipher.getAuthTag() }; // 16-byte (128-bit) tag
}

export function verifyHmac(key: Buffer, payload: Buffer, expectedTag: Buffer): boolean {
  const computed = createHmac("sha384", key).update(payload).digest();
  return computed.length === expectedTag.length && timingSafeEqual(computed, expectedTag);
}
```

## 4. Secrets Lifecycle & Zero-Leak Containment

- **Storage & Runtime:** Never hardcode credentials, keys, or DB passwords in source, `.env` committed to git, container layers, error traces, or client bundles. Prefer short-lived federated credentials (**OIDC / Workload Identity**) over static keys; store unavoidable secrets in KMS / Secrets Manager with automated rotation.
- **Output Hygiene:** Mask all secrets as `***REDACTED***` in logs, crash dumps, and scanner reports. Run `python3 scripts/security_static_scan.py <path> --mode secrets` in pre-commit and CI gates.
- **15-Minute Leak Containment Runbook:** Any secret pushed to a git repo, CI log, or chat transcript is **permanently compromised**:
  1. **Revoke & Rotate immediately** (do this *before* rewriting git history — scrapers harvest public pushes in seconds).
  2. **Audit blast radius** (cloud/API audit logs for unauthorized calls since commit timestamp).
  3. **Purge history & CI logs** (`git filter-repo`, delete workflow run logs, force-push protected branches) and add a regression check to prevent re-introduction. *(For production incident coordination and rollback, cross-link `ship-ops`.)*
