# Post-Quantum Cryptography (PQC) & CBOM Inventory

Use this reference when migrating transport, SSH, PKI, or data-at-rest cryptography to post-quantum standards, resolving classical-vs-PQC deprecations, or building a CycloneDX 1.6 Cryptographic Bill of Materials (CBOM).

> **2026 Override Law:** Pre-2026 guidance recommending standalone RSA-2048/3072, ECDH/ECDSA P-256, or Ed25519 is superseded for forward-looking systems by **NIST IR 8547 (Oct 2026)** and **RFC 10024 (Aug 2026)**. Classical public-key algorithms remain Shor-vulnerable (`nistQuantumSecurityLevel: 0`) and require hybrid PQC migration paths now.

## 1. HNDL Urgency & Mosca's Theorem

- **Quantum Threat Horizon:** Fault-tolerant factoring estimates for **RSA-2048** dropped from 20M qubits to **< 1M noisy physical qubits in < 1 week**. Passive adversaries recording encrypted traffic today can decrypt it once a Cryptographically Relevant Quantum Computer (CRQC) arrives (**Harvest Now, Decrypt Later — HNDL**).
- **Mosca's Theorem ($X + Y > Z$):** Begin migration immediately whenever migration duration ($X$) plus required data confidentiality shelf-life ($Y$, commonly 10–20 years) exceeds time to CRQC arrival ($Z$). Enterprise cryptographic migrations routinely span over a decade.
- **Migration Priority Order:**
  1. **External Key Exchange first (HNDL exposed today):** TLS 1.3 ingress/egress, SSH, VPNs, and long-retention encrypted backups.
  2. **Long-lived Roots & Code/Firmware Signing second:** Devices/firmware remaining in service past CRQC availability must verify quantum-resistant signatures.
  3. **Internal Service PKI & Short-Lived Signatures third:** Transition alongside crypto-agility upgrades.

## 2. NIST PQC Standards, Exact Wire Sizes & Deadlines

| Primitive Class | Shor/Grover-Impacted Classical | Approved PQC Replacement | Exact Wire / Key Sizes | Mandatory Deadlines |
| :--- | :--- | :--- | :--- | :--- |
| **KEM / Key Exchange** | RSA, DH, ECDH, X25519 (**Shor-broken**) | **FIPS 203:** `ML-KEM-512` (Cat 1), **`ML-KEM-768`** (Cat 3 default), **`ML-KEM-1024`** (Cat 5 CNSA 2.0); **HQC** (code-based backup selected Mar 2025, pk ~2.2–7.2 KB (2,249 B / 4,522 B / 7,245 B; pk+ct ~6.7–21.7 KB)) | `ML-KEM-512`: ek 800 B / dk 1,632 B / ct 768 B; `ML-KEM-768`: ek 1,184 B / dk 2,400 B / ct 1,088 B; `ML-KEM-1024`: ek 1,568 B / dk 3,168 B / ct 1,568 B (all shared secrets = 32 B) | **RFC 10024 (Aug 2026)** TLS 1.3; **NIST IR 8547 (Oct 2026)** apps/services PQC support; **EO 14412 / OMB M-26-15** federal KEM by **Dec 31, 2030**. |
| **Digital Signatures (General)** | RSA-PSS/PKCS#1, ECDSA, Ed25519, DSA (**Shor-broken**) | **FIPS 204:** `ML-DSA-44` (Cat 2), **`ML-DSA-65`** (Cat 3 default), **`ML-DSA-87`** (Cat 5 CNSA 2.0); **FIPS 206 `FN-DSA`** (compact NTRU/Falcon, draft late 2026) | `ML-DSA-44`: pk 1,312 B / sk 2,560 B / sig 2,420 B; `ML-DSA-65`: pk 1,952 B / sk 4,032 B / sig 3,309 B; `ML-DSA-87`: pk 2,592 B / sk 4,896 B / sig 4,627 B | **EO 14412 / OMB M-26-15** federal sigs by **Dec 31, 2031**; **NIST IR 8547:** all classical PK **deprecated > 2030**, **disallowed > 2035** (hybrids allowed > 2035). |
| **Hash-Based Signatures** | RSA/ECDSA root CAs, firmware signing (**Shor-broken**) | **FIPS 205:** `SLH-DSA` (stateless, SHA2/SHAKE × 128/192/256 × `s`/`f`); **NIST SP 800-208:** `LMS`/`XMSS` (stateful) | `SLH-DSA`: pk 32/48/64 B; sig `128s`=7,856 B, `128f`=17,088 B, `192s`=16,224 B, `192f`=35,664 B, `256s`=29,792 B, `256f`=49,856 B | **CNSA 2.0:** `LMS`/`XMSS` exclusive for SW/firmware signing by **Dec 31, 2030**. **NEVER** reuse a stateful `LMS`/`XMSS` leaf index (monotonic HSM counter only; else use stateless `SLH-DSA`/`ML-DSA`). |
| **Symmetric Encryption** | `AES-128` (**Grover-weakened** to ~64-bit PQ), 3DES/RC4 (**broken**) | **`AES-256-GCM`**, **`AES-256-GCM-SIV`**, **`XChaCha20-Poly1305`** (256-bit key → 128-bit PQ) | 256-bit key, 96-bit (GCM) or 192-bit (XChaCha) nonce, 128-bit tag | Mandatory 256-bit symmetric widening for CNSA 2.0 and long-lived confidentiality. |
| **Hashing / KDF / MAC** | MD5/SHA-1 (**broken**); `SHA-256` (128-bit classical collision, 256-bit classical preimage; 128-bit PQ preimage) | **`SHA-384` / `SHA-512` / `SHA3-384/512`**, `HMAC-SHA256/384` (≥ 256-bit key), `HKDF-SHA256/384` | 384–512 bit digest for CNSA 2.0 | **CNSA 2.0** requires `SHA-384` or `SHA-512` (FIPS 180-4). |

**Hard Compliance Gates:**
- **Oct 27, 2026 — NIST IR 8547 (Final):** Applications and services must support PQC algorithms; key-establishment schemes `< 112` bits classical strength and ALL quantum-vulnerable classical PK (including RSA-2048/3072, P-256, Ed25519) are **deprecated after 2030** and **disallowed after 2035**. Hybrid schemes remain permitted past 2035.
- **Jan 1, 2027 — NSA CNSA 2.0 Procurement Gate:** All new NSS acquisitions must support `ML-KEM-1024`, `ML-DSA-87`, `LMS`/`XMSS`, `AES-256`, and `SHA-384`/`SHA-512`. Legacy networking/signing phase-out: **Dec 31, 2030**; NSS baseline operational compliance: **Dec 31, 2031**; OS/cloud/PKI exclusive: **2033**; NSM-10 final sunset: **2035**.

## 3. RFC 10024 TLS 1.3 Hybrid KEX & OpenSSH 10.0+

| TLS 1.3 Named Group (RFC 10024) | Codepoint | Exact Client Share Size | Wire Concatenation Order | Target Profile |
| :--- | :---: | :---: | :--- | :--- |
| **`X25519MLKEM768`** *(Rec: `Y`)* | `0x11EC` | **1,216 B** | `ML-KEM-768` ek (1,184 B) **first** ‖ `X25519` (32 B) | Default practical TLS 1.3 hybrid (replaces deprecated `0x6399` draft) |
| **`SecP256r1MLKEM768`** *(Rec: `N`)* | `0x11EB` | **1,249 B** | `secp256r1` (65 B) ‖ `ML-KEM-768` ek (1,184 B) | FIPS-approved hybrid shared secrets |
| **`SecP384r1MLKEM1024`** *(Rec: `N`)* | `0x11ED` | **1,665 B** | `secp384r1` (97 B) ‖ `ML-KEM-1024` ek (1,568 B) | High-security FIPS / CNSA 2.0 environments |

- **SP 800-56C Hybrid Combiner Law:** Combining an approved secret `Z` and another secret `T` is valid under NIST SP 800-56C composite key establishment ONLY when the protocol explicitly specifies the concatenation order (`Z || T` vs `T || Z`). Reversing order breaks interop and formal combiner proofs. FIPS 203 `ML-KEM` output is already a uniform 32-byte shared secret and does not require extra standalone derivation.
- **RNG Hygiene (RFC 10024 Sec. 10 / FIPS 203 / RFC 8937 / RFC 9846):** Disclosing RNG outputs can compromise internal RNG state; follow FIPS 203 RBG guidance and generate all ephemeral scalars via audited OS CSPRNGs (`NIST SP 800-56A`, `RFC 7748`).

```nginx
# Nginx + OpenSSL 3.5+ — RFC 10024 Hybrid TLS 1.3
ssl_protocols TLSv1.3;
ssl_ecdh_curve X25519MLKEM768:X25519:prime256v1;
# Probe ingress/egress middleboxes before cutover:
# openssl s_client -connect api.example.com:443 -groups X25519MLKEM768 -tls1_3
```

```go
// Go 1.24+ — Explicit TLS 1.3 with X25519MLKEM768 preferred
tlsCfg := &tls.Config{
    MinVersion:       tls.VersionTLS13,
    CurvePreferences: []tls.CurveID{tls.X25519MLKEM768, tls.X25519, tls.CurveP256},
}
// Isolated legacy DPI rollback ONLY when proven necessary: GODEBUG=tlsmlkem=0
```

```text
# OpenSSH 10.0+ (/etc/ssh/sshd_config) — PQC KEX default + phishing-resistant keys
KexAlgorithms mlkem768x25519-sha256,sntrup761x25519-sha512
PasswordAuthentication no
PermitRootLogin no
# OpenSSH 10.1+ clients enable `WarnWeakCrypto on` by default.
# NEVER silence WarnWeakCrypto globally — upgrade the target sshd instead.
```

## 4. Production Rollout Traps, Crypto-Agility & `KyberSlash`

1. **`> 1500 B` MTU Fragmentation & Middlebox DPI Drops (`sec/pqc-mtu-middlebox-drop`):** `X25519MLKEM768` pushes TLS `ClientHello` to ~1,400–1,600+ B (> 1,460 B TCP MSS / > 1,280 B IPv6 QUIC min). Legacy DPI firewalls and WAFs silently drop multi-packet ClientHellos. Probe every ingress/egress firewall path in staging with `openssl s_client -groups X25519MLKEM768`, patch middlebox firmware, keep TLS 1.3 GREASE enabled, and retain a per-peer rollback switch.
2. **ML-DSA Certificate Chain Bloat & Variable-Length Envelopes (`sec/pqc-fixed-column-truncation`):** Multi-tier ML-DSA X.509 chains + SCTs grow from ~4 KB to **15–30+ KB** (exceeding TCP IW10 ~14 KB). Fixed DB columns (`VARCHAR(64)` / `BYTEA(64)` sized for Ed25519) silently truncate 3,309–4,627 B `ML-DSA` signatures.
   - **Rule:** Store versioned `{alg_id, key_id, version, payload}` variable-length envelopes everywhere; keep PKI chains shallow (2-tier); ensure WAF/proxy cert buffers are `>= 64 KB`; adopt **Merkle Tree Certificates (MTCs)** as WebPKI support rolls out.
3. **Legacy HSM Bottlenecks:** Verify vendor FIPS 140-3 CMVP PQC roadmap before hardware refresh; decouple KEK (cloud KMS/HSM supporting ML-KEM/ML-DSA) from DEK (`AES-256-GCM`) and automate short-TTL cert rotation (ACME / SPIFFE-SPIRE).
4. **`KyberSlash` Constant-Time Hygiene (`sec/pqc-non-constant-time`):** Secret-dependent CPU division instructions in unhardened Kyber/ML-KEM implementations leaked private keys over timing side channels. **Ban hand-rolled PQC.** Use audited constant-time providers (OpenSSL 3.5+, BoringSSL, AWS-LC, Go 1.24+ `crypto/mlkem`) and verify native builds dynamically with `dudect` or Timecop.

## 5. CycloneDX 1.6 CBOM Inventory

Maintain an automated Cryptographic Bill of Materials (CBOM) tracking every algorithm, protocol, key, and certificate across repositories and configs. Assets with **`nistQuantumSecurityLevel: 0`** represent immediate Shor-vulnerable migration debt.

```bash
# Generate CycloneDX 1.6 CBOM from source and server configs
python3 scripts/security_static_scan.py <repo_path> --mode pqc --cbom cbom.cdx.json
```

```json
{
  "bomFormat": "CycloneDX",
  "specVersion": "1.6",
  "components": [
    {
      "type": "cryptographic-asset",
      "name": "RSA-2048",
      "cryptoProperties": {
        "assetType": "algorithm",
        "algorithmProperties": {
          "primitive": "pke",
          "parameterSetIdentifier": "2048",
          "nistQuantumSecurityLevel": 0
        }
      },
      "properties": [
        { "name": "nist:ir8547:deprecatedAfter", "value": "2030" },
        { "name": "nist:ir8547:disallowedAfter", "value": "2035" }
      ]
    }
  ]
}
```
