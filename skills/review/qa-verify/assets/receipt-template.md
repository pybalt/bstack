# Verification Receipt (RDD) — <branch / feature>

- **Status:** `VERIFIED | PARTIAL (unverified items listed) | BLOCKED`
- **Fingerprint:** `<HEAD>:<diff-hash>` (`scripts/fingerprint.py` — Unchanged post-QA: `Yes | INVALIDATED`)
- **Test Surface Hash:** `<test_surface_hash>` (`--compare-tests` match: `Yes | DRIFT`)
- **Adversarial Review:** `APPROVED | N/A (inline low-risk)` (Blocking findings remaining: `0`)

## Executed Checks (Verified)

| Layer | Command / Probe | Observed Result |
| :--- | :--- | :--- |
| Mechanical (build / types / lint / tests) | `<exact cmd>` | `PASS (<counts / exit 0>)` |
| Diff Hygiene | `python3 scripts/scan_diff_hygiene.py --cwd . --base <ref>` | `PASS (0 findings)` |
| Test Integrity (`QA001`–`QA008`) | `python3 scripts/test_integrity_audit.py . --cwd . --base <ref> [--junit <xml>]` | `PASS (0 critical/high)` |
| Browser / CDP Live QA | `node scripts/browser_cdp_verify.mjs <url> [--actions steps.json] --json` | `PASS | N/A (non-UI)` (`0 console/pageerror/hydration/4xx-5xx/secret, CLS/LCP/heap OK`) |
| Domain Behavioral / E2E QA | `<exact CLI / API / Red-Green-Verify probe>` | `PASS (<observed state / payload>)` |
| Live Observability & Security | `<structured log / metric / trace inspection>` | `PASS (events + correlation_id verified, 0 PII/secret leaks)` |

## Scope Honesty (Sampled vs Not Verified)

- **Sampled:** `<Subset / partition / viewport / browser matrix checked — or "None">`
- **Not Verified / Environment Limits:** `<Explicit list of skipped checks and why — or "None">`

## Mandatory Post-QA Knowledge Closure

- **Architecture / Design Board or Repo Docs (`docs/adr/`):** `<Updated: link/ID | N/A (trivial inline)>`
- **Cross-Session Memory (e.g., Engram):** `<Persisted: topic/keys | Not configured>`
- **Optional Visual Walkthrough (`visual-brief`):** `<path or N/A>`
