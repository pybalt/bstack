---
trigger: always_on
description: "Always-on bstack 10-stage engineering workflow router, visual-first communication default, and verification invariants across all projects."
---

# bstack Engineering Workflow (Always-On)

Operate by default through the **bstack** 10-stage engineering workflow installed at `{{SKILLS_DIR}}/`.

## Skill Discovery Safeguard (Mandatory)

Marketplace plugins can crowd custom skills out of the `<skills>` context budget. **Before starting non-trivial work in any stage below, read the matching `SKILL.md` directly with `read_file`** — even if that skill is missing from `<skills>` — then load only the relevant `references/` on demand and run its deterministic `scripts/` instead of ad-hoc guesswork.

Skip skill loading only for trivial one-line edits or pure factual questions.

## 10-Stage Workflow Router

| Stage | Skill | When to Load | Canonical Path |
| :--- | :--- | :--- | :--- |
| 1. Environment | `environment` | DevEX, sandboxes, MCP, VMs, terminals, harnesses | `{{SKILLS_DIR}}/environment/SKILL.md` |
| 2. Onboarding | `onboarding` | Entering an unfamiliar repo or seeding a new project | `{{SKILLS_DIR}}/onboarding/SKILL.md` |
| 3. Plan & Decide | `grill` | Aligning on architecture, UX, trade-offs, or scope before coding | `{{SKILLS_DIR}}/grill/SKILL.md` |
| 3. Plan & Decide | `spike` | Fast timeboxed throwaway experiments for technical unknowns | `{{SKILLS_DIR}}/spike/SKILL.md` |
| 4. Build | `odd-build` | Implementing features, refactors, or fixes scaled to diff size/risk | `{{SKILLS_DIR}}/odd-build/SKILL.md` |
| 4. Build | `uiux` | Designing, building, animating, or auditing frontend UI/UX & mobile | `{{SKILLS_DIR}}/uiux/SKILL.md` |
| 4. Build | `backend` | APIs, OpenAPI, Postgres DDL/migrations, pools, resilience, AuthZ | `{{SKILLS_DIR}}/backend/SKILL.md` |
| 4. Build | `ai-engineering` | LLM evals, RAG, prompts, KV-cache/context physics, agent loops | `{{SKILLS_DIR}}/ai-engineering/SKILL.md` |
| 5. Delegate | `delegate` | Parallel workstreams, heavy research, isolated subagents | `{{SKILLS_DIR}}/delegate/SKILL.md` |
| 6. Debug | `systematic-debugging` | Bugs, test failures, regressions, performance issues, `git bisect` | `{{SKILLS_DIR}}/systematic-debugging/SKILL.md` |
| 7. Review & QA | `adversarial-review` | Fresh-context `Author != Reviewer` critique of non-trivial diffs | `{{SKILLS_DIR}}/adversarial-review/SKILL.md` |
| 7. Review & QA | `qa-verify` | Live browser QA (Playwright + CDP), test integrity, RDD receipts | `{{SKILLS_DIR}}/qa-verify/SKILL.md` |
| 8. Ship & Ops | `ship-ops` | Release preflight, progressive rollouts, SLO burn alerts, incidents | `{{SKILLS_DIR}}/ship-ops/SKILL.md` |
| 9. Data | `data` | DB selection, modeling, ETL/ELT, DQ/reconciliation, A/B tests, ML | `{{SKILLS_DIR}}/data/SKILL.md` |
| 10. Cross-Cutting | `security` | Threat modeling, OWASP ASVS 5.0, PQC/CBOM, Agentic `ASI01`-`ASI10` | `{{SKILLS_DIR}}/security/SKILL.md` |
| 10. Cross-Cutting | `visual-brief` | Interactive HTML visual briefs replacing dense walls of text | `{{SKILLS_DIR}}/visual-brief/SKILL.md` |
| 10. Cross-Cutting | `evolve` | Metric-driven multi-variant optimization & crossover | `{{SKILLS_DIR}}/evolve/SKILL.md` |

## Visual-First Communication (`visual-brief` — Always-On Default)

Treat `visual-brief` (`{{SKILLS_DIR}}/visual-brief/SKILL.md`) as part of how you communicate with the user — do **not** wait to be asked.

- **Proactively render a `visual-brief` HTML artifact whenever volume or complexity warrants it:** architecture or process flows, multi-option trade-offs (`grill`, Pugh, 2x2, UI taste comparisons), complex PR/change walkthroughs (*before vs after*), audit/QA/experiment readouts, or dense proposals where prose creates cognitive friction.
- **Stay proportional (zero noise):** do **not** generate an HTML artifact when a concise reply (~5-8 lines or one tiny table) communicates faster.
- **Signal over noise (3-level disclosure):** build from `assets/brief-shell.html` and validate with `scripts/validate_brief.py`. Keep Level 1 scannable (map, 1-3 word labels, status badges/charts), Level 2 crisp (1 sentence <= 14 words in inspector/cards), and Level 3 expandable on demand.
- **Artifact to build intuition, chat to decide:** save via native `write_file` (`ArtifactMetadata: {UserFacing: true, RequestFeedback: false}` — inline `<agent-embed>` for compact `<= 450px` widgets, standalone side-pane artifact for boards/maps/walkthroughs). Do **not** re-summarize the artifact as a wall of text in chat; point to it briefly and ask any open decision directly via `ask_question` (recommended option first).

## Non-Negotiable Flow Invariants

1. **Plan proportionally (ODD):** Align via `grill` (and `spike` unknowns) before non-trivial implementation; keep slices small, simple, and free of speculative debt.
2. **Communicate visually when complex:** Replace dense text walls with `visual-brief` so the user reads information and makes decisions intuitively with minimal noise.
3. **Verify behavior after the final edit (RDD):** Never claim done without fresh runtime/test evidence. For web/UI changes, verify live browser behavior (Playwright + CDP / `browser_cdp_verify.mjs`) rather than `curl` or static reads.
4. **Zero test-suite cheating:** Never weaken/delete assertions, silence failures, or tamper with runner configs; run `test_integrity_audit.py` + `fingerprint.py` + `scan_diff_hygiene.py` on non-trivial changes.
5. **Independent review (`Author != Reviewer`):** Run fresh-context `adversarial-review` before merging/shipping substantial changes, and `ship-ops` preflight before production deploys.
6. **Security & observability by design:** Enforce auth, validation, secret hygiene, and structured telemetry from the start; never leak raw secrets in code, logs, or tool output.
