# Cloud, Containers, SSRF & Pragmatic Threat Modeling

Use this reference when defending outbound fetchers against SSRF/IMDS credential theft, hardening containers and untrusted-code sandboxes, enforcing multi-tenant & admin isolation, or running STRIDE and Attack-Tree threat models.

> **Ownership Note:** For warehouse SQL RLS/CLS policies, cross-link `data`. For VM/SSH/Tailscale/worktree harness operations, cross-link `environment`. For production incident escalation and rollbacks, cross-link `ship-ops`.

## 1. SSRF Defense & Cloud Metadata Hardening (`API7` / CWE-918)

### Cloud Metadata Guardrails (Enforce at Infrastructure & OS Layer)
- **AWS IMDSv2 Mandatory:** Require session tokens (`HttpTokens = required`) AND set **`HttpPutResponseHopLimit = 1`** so containers inside EC2 hosts cannot request IMDSv2 tokens across the extra bridge hop.
- **GCP Metadata:** Require `Metadata-Flavor: Google` and bind workloads to least-privilege service accounts (Workload Identity); disable legacy v0.1/v1beta1 endpoints.
- **OS Firewall Fail-Safe:** Drop outbound access from unprivileged app/agent UIDs to `169.254.169.254` and `fd00:ec2::254` via `nftables`/`iptables`.

```hcl
# Terraform: AWS EC2 mandatory IMDSv2 with hop limit = 1
metadata_options {
  http_endpoint               = "enabled"
  http_tokens                 = "required"
  http_put_response_hop_limit = 1
}
```

### Application-Layer DNS-Pinned Fetcher (`sec/ssrf-imds-rebinding`)
Never validate a URL string once and let an HTTP client re-resolve DNS or follow `302` redirects — attackers defeat naive checks via **DNS rebinding**, **HTTP 302 redirects to `169.254.169.254`**, and **IPv4-mapped IPv6 (`::ffff:127.0.0.1`, `::ffff:169.254.169.254`)**.

1. Parse URL strictly; allowlist only `https:` (or `http:` only if explicitly justified) and standard ports (`443`, `80`).
2. Resolve DNS **once** via `socket.getaddrinfo`, unwrap any IPv4-mapped IPv6 address (`ip.ipv4_mapped`), and reject any address that is private (`RFC 1918`), loopback (`127.0.0.0/8`, `::1`), link-local (`169.254.0.0/16`, `fe80::/10`), CGNAT (`100.64.0.0/10`), ULA (`fc00::/7`), multicast, reserved, or unspecified (`0.0.0.0/8`, `::`).
3. Connect directly to the **validated pinned IP** while sending the validated `Host` / TLS SNI header — preventing a second DNS lookup (rebinding).
4. **Disable redirects** by default (or re-run steps 1–3 on every redirect hop with a max-hop cap of 3), and route external webhook/fetcher workloads through a dedicated **domain-allowlisted egress proxy**.

```python
# SSRF-safe IP validator (handles IPv4, IPv6, IPv4-mapped IPv6, and CGNAT)
import ipaddress, socket
from urllib.parse import urlparse

CGNAT_NET = ipaddress.ip_network("100.64.0.0/10")

def resolve_and_validate_host(raw_url: str) -> tuple[str, str, int]:
    parsed = urlparse(raw_url)
    if parsed.scheme not in {"https"} or not parsed.hostname:
        raise ValueError("Only https URLs with an explicit hostname are permitted")
    port = parsed.port or 443
    if port not in {443}:
        raise ValueError("Non-standard egress port blocked")
    for _, _, _, _, sockaddr in socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(sockaddr[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if (
            ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified or (ip.version == 4 and ip in CGNAT_NET)
        ):
            raise ValueError(f"Blocked non-public destination IP: {ip}")
        return parsed.hostname, str(ip), port
    raise ValueError("DNS resolution returned no valid address")
```

## 2. Container & Untrusted-Workload Isolation (`sec/container-root-escape`)

- **Standard App Containers:** Pin base images by immutable `@sha256:...` digest, use distroless/minimal runtime stages, run as non-root (`USER 65532:65532`), mount root filesystem read-only, forbid privilege escalation, drop `ALL` Linux capabilities, and enforce `RuntimeDefault` seccomp.
- **Untrusted User / Agent Code Execution:** Standard Linux namespaces/cgroups share the host kernel and are **not** a hard sandbox against hostile code (`ASI05`). Isolate untrusted code or agent shells inside **gVisor**, **Kata Containers**, or **Firecracker microVMs** with default-deny network egress and zero host filesystem mounts.

```dockerfile
# Hardened distroless container pattern
FROM gcr.io/distroless/static-debian12@sha256:0000000000000000000000000000000000000000000000000000000000000000
COPY --from=builder --chown=65532:65532 /out/app /app
USER 65532:65532
ENTRYPOINT ["/app"]
```

```yaml
# Kubernetes Pod / Container securityContext baseline
securityContext:
  runAsNonRoot: true
  runAsUser: 65532
  readOnlyRootFilesystem: true
  allowPrivilegeEscalation: false
  capabilities:
    drop: ["ALL"]
  seccompProfile:
    type: RuntimeDefault
```

## 3. Multi-Tenant Isolation, Admin Layers & Authorized Testing Bounds

- **Cross-Tenant Isolation (`ASVS V8.4`):** Every multi-tenant operation MUST bind tenant identity from the verified server session/token (never client-supplied `tenant_id` headers/params) across SQL queries, object-storage key prefixes, cache keys, queues, and vector indexes.
- **Multi-Layer Admin Interfaces (`ASVS V8.4`):** Never secure admin panels solely by VPN, IP allowlist, or internal network location. Layer **continuous identity verification, phishing-resistant MFA (FIDO2/WebAuthn), device posture checks, risk scoring, and immutable audit logging**.
- **Authorized Security Testing Boundaries:** When executing authorized red-team or adversarial tests:
  1. Require written scope authorization and an isolated non-production lab containing **zero production PII or real credentials**.
  2. Enforce target scope in the **OS/network layer** (`iptables -P OUTPUT DROP` + explicit lab CIDR allowlist) — never via LLM system prompts.
  3. Require **non-LLM verification oracles** (HTTP status/diff, OOB callback, timing/log evidence) to eliminate hallucinated findings, plus rate caps and an immutable command audit log.

## 4. Pragmatic Threat Modeling (STRIDE + Attack Trees)

Systems break at **trust boundaries** (weakest link) and fail operationally when excessive friction drives users into shadow bypasses (**usability is security**). Capture every significant design in `assets/threat-model-template.md` before coding:

1. **Draw Trust Boundaries & Data Flows:** Mark every point where privilege level, network zone, tenant, or untrusted-to-trusted data transitions occur.
2. **Walk STRIDE at Each Boundary:**
   - **S**poofing (identity forgery) → MFA, pinned JWT `alg`/`aud`/`iss`, mTLS, signed agent envelopes.
   - **T**ampering (data/code mutation) → AEAD, SQL parameterization, SHA-pinned CI, hash-locked MCP manifests.
   - **R**epudiation (deniable actions) → Encoded logs shipped to logically separate immutable store.
   - **I**nformation Disclosure (leaks/HNDL) → Hybrid PQC TLS/SSH, SSRF/IMDSv2 blocks, BOPLA DTO allowlists, secret scanning.
   - **D**enial of Service (exhaustion) → Rate limits, async queues, concurrency/recursion caps, circuit breakers.
   - **E**levation of Privilege (sandbox/authz escape) → BOLA/BFLA middleware, non-root containers, gVisor/Firecracker, `permissions: {}`.
3. **Build a Lightweight Attack Tree for the Top 1–2 Crown-Jewel Goals:** Decompose the root attacker goal (e.g., *"Exfiltrate Customer DB"*) into concrete **OR / AND** sub-goals down to testable leaf conditions (e.g., `SSRF -> IMDSv1 -> IAM Role` OR `CI @v4 hijack -> runner memory dump`). Attach a **binary verification gate** to each leaf so security controls stay continuously proven.
