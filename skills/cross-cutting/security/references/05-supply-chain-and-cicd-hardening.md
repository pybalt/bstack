# Supply Chain & CI/CD Hardening

Use this reference when authoring or auditing GitHub Actions workflows, package-manager installs, OIDC publishing, SLSA provenance attestations, SBOM inventories, or third-party vulnerability SLAs.

## 1. Real-World 2025–2026 Compromise Blueprints

- **`tj-actions/changed-files` (`CVE-2025-30066`, Mar 2025, CISA KEV):** An upstream compromise (`reviewdog/action-setup@v1`, `CVE-2025-30154`) leaked a bot PAT that repointed mutable version tags (`v1`..`v45.0.7`) to a malicious commit dumping `Runner.worker` process memory secrets directly into public CI logs across 23,000+ repositories.
  - **Root Lesson:** Mutable `@v4`/`@main` tags execute arbitrary upstream code inside your secret-bearing runner. Pin every action to a **full 40-character commit SHA**, eliminate static PATs, restrict runner egress, and disable persisted git credentials.
- **Shai-Hulud / CHAINDROP npm & PyPI Worms (2025–2026):** Self-replicating supply-chain worms ran during package `postinstall` hooks, exfiltrated maintainer and CI publish tokens from developer laptops and build runners, and automatically published backdoored updates across co-owned and transitive packages.
  - **Root Lesson:** Eliminate long-lived npm/PyPI publish tokens via **OIDC Trusted Publishers**, run CI installs with lifecycle scripts disabled (`npm ci --ignore-scripts`) and hash-locked lockfiles (`uv sync --locked`), enforce dependency cooldown windows (`>= 48–72 h`), and block arbitrary CI egress.

## 2. GitHub Actions Hardening Rules (`zizmor`-Clean Baseline)

| Scanner Rule / Control | Vulnerable Pattern | Deterministic Remediation |
| :--- | :--- | :--- |
| **`SEC011` (`unpinned-uses`)** | `uses: actions/checkout@v4` or `@main` | Pin **full 40-char commit SHA** with human-readable version comment: `uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2`. Verify SHA belongs to the canonical upstream repo (`impostor-commit` defense) and automate bumps via Dependabot/Renovate. |
| **`SEC012` (`template-injection`)** | `run: echo "${{ github.event.pull_request.title }}"` | **BAN `${{ github.event.* }}` inside `run:` blocks.** Bind untrusted event fields (`title`, `body`, `head.ref`, `head.label`, `comment.body`, `commits.*.message`) into step `env:` and reference double-quoted `"$VAR"` in shell. Sanitize values before writing `$GITHUB_ENV` / `$GITHUB_PATH`. |
| **`SEC013` (`dangerous-triggers`)** | `on: pull_request_target` + `actions/checkout` with `ref: ${{ github.event.pull_request.head.sha }}` | **NEVER check out or execute untrusted fork code in `pull_request_target`.** Split into an unprivileged `pull_request` workflow (produces build/data artifact) + a privileged `workflow_run` workflow (strictly parses artifact data; never runs untrusted scripts). |
| **`SEC014` (`excessive-permissions`)** | Missing top-level `permissions:` or `permissions: write-all` | Set top-level **`permissions: {}`** (zero ambient scopes) and grant minimal per-job permissions (`contents: read`, `id-token: write`, `attestations: write`). |
| **`SEC015` (`persist-credentials`)** | Default `actions/checkout` stores `GITHUB_TOKEN` in `.git/config` | Set **`persist-credentials: false`** on every `actions/checkout` step and never upload `.git/` directories in build artifacts (`artipacked`). |
| **Runner Egress Isolation** | Unrestricted runner outbound internet | Add runner egress policy/allowlist (e.g., `Harden-Runner` audit/block mode) to stop silent token exfiltration even if a build tool is trojanized. |

## 3. Copy-Ready Hardened GitHub Actions Workflow

```yaml
name: ci-release
on:
  push:
    branches: [main]
  pull_request:

permissions: {} # Zero ambient permissions — grant least privilege per job

jobs:
  build-and-attest:
    runs-on: ubuntu-latest
    permissions:
      contents: read
      id-token: write       # Ephemeral OIDC token (no static cloud/registry secrets)
      attestations: write   # SLSA build provenance
    steps:
      - uses: actions/checkout@11bd71901bbe5b1630ceea73d27597364c9af683 # v4.2.2
        with:
          persist-credentials: false

      - name: Safely inspect PR title via env (zero template injection)
        env:
          PR_TITLE: ${{ github.event.pull_request.title }}
        run: printf '%s\n' "$PR_TITLE"

      - name: Deterministic dependency install (block postinstall worms)
        run: |
          npm ci --ignore-scripts
          npm test

      - name: Emit SLSA provenance attestation
        if: github.ref == 'refs/heads/main'
        uses: actions/attest-build-provenance@c074443f1aee8d4aeeae555aebba3282517141b2 # v2.2.3
        with:
          subject-path: dist/*.tgz
```

## 4. OIDC Publishing, Lockfiles, SLSA & Remediation SLAs

- **OIDC Trusted Publishers Over Static Tokens:** Configure PyPI Trusted Publishers, npm OIDC provenance publishing, and AWS/GCP Workload Identity Federation so CI jobs mint short-lived tokens bound to exact repo/branch/workflow claims — **zero static publish secrets in GitHub Secrets**.
- **Lockfile & Install Integrity:**
  - JavaScript/TypeScript: `npm ci --ignore-scripts` (or `pnpm install --frozen-lockfile --ignore-scripts`); explicitly allowlist only audited native build scripts.
  - Python: `uv sync --locked` or `pip install --require-hashes -r requirements.lock`.
  - Cooldown policy: configure Renovate/Dependabot with a **48–72 hour minimum release age** for routine non-CVE updates so worm-compromised releases are yanked before auto-merging.
- **SLSA Provenance & Artifact Signing:** Emit verifiable **SLSA Build Level 2/3** provenance (`actions/attest-build-provenance`) and sign container images/releases with **Sigstore Cosign** keyless OIDC; verify signatures and digests (`@sha256:...`) at deployment admission.
- **SBOM Inventory & Risk-Based Vulnerability SLAs (`ASVS V15.1`):**
  - Generate and publish a complete **SBOM** (CycloneDX 1.6 or SPDX) on every release, sourcing packages solely from trusted, maintained registries.
  - Define and enforce **risk-based remediation time frames** prioritized by **CISA KEV + exploitability + code reachability** (not raw CVSS alone):
    - **Actively exploited (KEV) / Reachable Critical:** `<= 24–72 hours`
    - **Reachable High:** `<= 7–14 days`
    - **Medium:** `<= 30 days`
    - **Low / Unreachable:** `<= 90 days` or documented risk acceptance with review expiry.
- **Automated CI Gate:** Run `python3 scripts/security_static_scan.py . --mode ci` (and `zizmor` where available) on every PR touching `.github/workflows/`.
