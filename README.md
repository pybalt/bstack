# bstack

Personal development skill stack for coding agents, organized **by engineering workflow stage** rather than by programming language or vendor CLI.

The canonical stack manifest lives in [`bstack.yaml`](./bstack.yaml) (**10 stages, 17 curated skills, 24 zero-dependency scripts** — 22 Python stdlib + 2 Node 22+ CDP), compatible with any agent supporting the `SKILL.md` standard (Antigravity, Claude Code, Codex, Cursor, Hermes, etc.).

## Core Principles

- **Proportional simplicity, zero technical debt:** overengineering is treated as a defect; ceremony and architecture scale with measured problem size and risk (**ODD** — Organic-Driven Development).
- **Observability & Security by Design (2026 PQC-Ready):** structured logs, high-cardinality wide events, SLO burn-rate gates, Post-Quantum Cryptography (NIST IR 8547 / CNSA 2.0 / RFC 10024 / CycloneDX 1.6 CBOM), OWASP ASVS 5.0, and Agentic Top 10 (`ASI01`–`ASI10`) trust boundaries are built in from day one, never deferred.
- **Verifying beats generating (RDD) + mandatory documentation closure:** frozen diff fingerprints, cross-model adversarial review (*Author ≠ Reviewer*), real behavioral QA, evidence-backed receipts that invalidate on 1-byte drift, and mandatory post-QA ADR/architecture/decision persistence to the workspace's knowledge sink(s).
- **Standards-compliant 3-tier Progressive Disclosure:** every skill separates lean `SKILL.md` routers from on-demand `references/`, deterministic zero-dependency `scripts/` (Python 3 stdlib & Node 22+ CDP, JSON stdout, exit `1` on blockers), and copy-ready `assets/` templates.
- **Context & environment parity:** prod-parity sandboxes gated by model privacy, Organizational Knowledge MCP, cross-session memory (e.g., [Engram](https://github.com/Gentleman-Programming/engram)), token-saving CLI proxies, and Linux-first execution.

## Workflow Stages

| # | Stage (`id`) | Scope | Skills |
| - | ------------ | ----- | ------ |
| 1 | **Environment** (`environment`) | DevEX, Organizational Knowledge MCP, persistent memory (Engram), deployments, private VMs (OpenSSH 10.0+ PQC KEX), terminal proxies, versioning, and harnesses. | `environment` |
| 2 | **Onboarding** (`onboarding`) | Fast codebase mapping for existing repos and guided seeding for new projects. | `onboarding` |
| 3 | **Plan & Decide** (`plan`) | Measured domain-aware grilling with engineering frameworks and quarantined spikes before coding. | `grill`, `spike` |
| 4 | **Build** (`build`) | ODD execution; unified UI/UX (5-layer cognitive-load critique, APCA CDP probe, charts/tables, motion, mobile QA); production backend systems (PG 11–18 zero-downtime DDL, OpenAPI 3.1/RFC 9457, resilience/pools/keep-alive, OAuth DPoP/JWT/ReBAC); AI engineering (error-analysis evals, Rogan-Gladen & `pass^k`, KV-cache prefix stability, ACI tools, bounded agents & MAST). | `odd-build`, `uiux`, `backend`, `ai-engineering` |
| 5 | **Delegate** (`delegate`) | Context-safe multi-agent orchestration, worktree isolation, and cross-family model routing. | `delegate` |
| 6 | **Debug** (`debug`) | Systematic 4-phase root-cause investigation with tight feedback loops and automated `git bisect`. | `systematic-debugging` |
| 7 | **Review & QA** (`review`) | Receipt-Driven Development (RDD): cross-model adversarial review (including PQC & `ASI01`–`ASI10` checks); frontier QA (`qa-verify v2`: Playwright + direct CDP live browser verification, anti-reward-hacking test integrity audits, PBT/Swarm/Mutation/DST/flakiness engineering, and fingerprint-bound receipts). | `adversarial-review`, `qa-verify` |
| 8 | **Ship & Ops** (`ship`) | Release preflight (`GO`/`CAUTION`/`NO-GO`), DORA AI-batch stability guards, progressive rings, configs-as-code LKG bounds, SLOs/MWMBR burn alerts & error-budget policy gates, high-cardinality OTel observability, tombstoned feature flags, incident command, and blameless postmortems. | `ship-ops` |
| 9 | **Data Architecture, Engineering & Science** (`data`) | Unified router covering DB/storage selection & throughput physics, modeling/contracts, idempotent pipelines/backfills, distributed systems & sketches, DQ/reconciliation & stat traps, FinOps/migrations/multi-tenant security, business metrics & RAG data pipelines, A/B experimentation & causality, ML leakage guards, optimization, and MLOps. | `data` |
| 10 | **Cross-Cutting** (`cross-cutting`) | Post-quantum cryptography (NIST IR 8547 / CNSA 2.0 / RFC 10024 / CycloneDX 1.6 CBOM), AppSec ASVS 5.0, AI/Agentic (`ASI01`–`ASI10` / CaMeL / MCP pinning), CI/CD supply-chain & static scanning; interactive visual briefs (19 pure-SVG charts, desktop + mobile); multi-family evolutionary optimization. | `security`, `visual-brief`, `evolve` |

## Repository Layout

- `bstack.yaml`: declarative manifest of workflow stages and skills.
- `skills/<stage>/<skill>/`: all 17 canonical, agent-agnostic skills (`SKILL.md`, `references/`, `scripts/`, `assets/`).
- `adapters/<agent>.json`: lightweight per-IDE runtime adapters (`antigravity`, `claude`, `codex`, `cursor`, `hermes`) automatically appended during install so skills leverage each host's native primitives (e.g., Antigravity HTML Artifacts & `<agent-embed>`, `ask_question`, `invoke_subagent`) without polluting the canonical skills.
- `rules/bstack-workflow.md`: portable always-on workflow rule template (10-stage skill router, visual-first communication via `visual-brief`, and ODD/RDD/security invariants) installed into `~/.gemini/config/rules/bstack-workflow.md` for Antigravity (disable with `--no-rules`).
- `install.py` / `install.ps1` / `install.sh`: installs the stack directly from `./skills/` (or a `.zip` bundle), applies the matching host adapter (disable with `--no-adapter`), and installs global workflow rules where supported (disable with `--no-rules`).
- `build.py`: validates every declared skill and optionally builds an offline `dist/bstack-<version>.zip` bundle with `MANIFEST.json` (`sha256` per file).

## Quick Install

Requires Python 3.10+ (standard library only). Clone and install directly into your agent:

```bash
git clone https://github.com/pybalt/bstack.git
cd bstack

# Linux / macOS (recommended for coding agent workflows)
./install.sh --agent claude
./install.sh --agent codex
./install.sh --agent cursor
./install.sh --agent antigravity
./install.sh --agent all --dry-run
```

```powershell
# Windows (PowerShell)
.\install.ps1 -Agent antigravity
.\install.ps1 -Agent claude
.\install.ps1 -Agent codex
.\install.ps1 -Agent cursor
.\install.ps1 -Agent all -DryRun
```

Default destination paths:

- **Antigravity**: `~/.gemini/config/skills/<skill>`
- **Claude Code**: `~/.claude/skills/<skill>`
- **Codex**: `~/.codex/skills/<skill>` (falls back to `~/.agents/skills/<skill>` if `~/.codex` does not exist)
- **Cursor**: `~/.cursor/skills/<skill>`
- **Hermes**: `~/.hermes/skills/<stage>/<skill>` (Unix) or `~/AppData/Local/hermes/skills/<stage>/<skill>` (Windows)

Useful flags: `--force` to overwrite existing skills, `--no-adapter` to install raw agent-agnostic skills without IDE-specific bindings, `--target <path>` for a custom directory, `--layout flat|layered` to choose flat or stage-nested folders, `--zip <bundle>` to install from a packaged archive, and `--dry-run` to preview changes.

### Validate & Package (Optional Offline Bundle)

```bash
# Verify all 17 declared skills resolve cleanly
python build.py --check

# Build dist/bstack-1.0.0.zip with MANIFEST.json (sha256 per file)
python build.py
```

## License

[MIT](./LICENSE) — Leonel Baltazar Bravo
