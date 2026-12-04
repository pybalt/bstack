# Rendered Browser Audit Probe (Measure, Do Not Grep)

Use this reference when **auditing** a live UI with real browser numbers instead of adjectives. Static source scans (`scripts/audit_ui.py`) catch copy tells, fonts, and CSS hygiene patterns, but they cannot measure real composited APCA contrast, actual rendered hit areas, prose line measure, or viewport clipping. Measure those on the rendered DOM.

## 1. What Is Measured (and Minimum Floors)

| Metric | Floor / Threshold | Why |
| :--- | :--- | :--- |
| **APCA Contrast (`\|Lc\|`)** | **>= 90** fluent body (`14–16px`); **>= 75** body & any text `< 14px`; **>= 60** labels/links `>= 14px`; **>= 45** large display (`>= 24px` bold / `>= 36px`); **>= 15** (`dL* >= 12`) non-text borders/inputs | WCAG 2 contrast ratios under-report dark-mode halation and polarity asymmetry; APCA models perceptual legibility |
| **Effective Touch / Hit Area** | **>= 44×44 px** at phone widths (`<= 520px`, touch-emulated); **>= 24×24 px** on pointer desktop | Checked via `elementFromPoint` on rendered pixels — catches occluded buttons and tight padding |
| **Prose Measure** | **45–75 characters** per line (`max-width: 65ch` default) | Lines past ~90ch trigger return-sweep tracking errors |
| **Horizontal Overflow** | **0 px** (`scrollWidth <= clientWidth`; inner scrollable containers excluded) | Surfaces mobile clipping and uncollapsed wide tables cleanly |
| **Outline & Hierarchy** | Single `H1`, clean size/weight/luminance tier steps, no skipped heading levels | Preserves pre-attentive Layer-Cake scan order and screen-reader landmarks |
| **Card Nesting & Echoes** | `maxCardDepth <= 2` (`cog/carditis`), unintentional repeated figures (`cog/echo`), and autonomous motion count (`cog/competing-motion`) | Quantifies container contour congestion and redundant cross-region noise |

## 2. Running the Zero-Dependency CDP Probe

Requires **Node 22+** (native WebSocket) and local Chrome, Chromium, or Edge (zero npm dependencies):

```sh
node scripts/audit_cdp.mjs <url-or-html-file> \
  --widths 390,1440 \
  --scope "main" \
  --theme light \
  --screenshots ./audit-shots \
  --json
```

### Supported Flags

| Flag | Purpose |
| :--- | :--- |
| `--widths 390,1440` | Comma-separated viewport widths; widths `<= 520` automatically enable touch emulation (`(pointer: coarse)`). Always test **at least 2 widths** (`390` mobile + `1440` desktop; add `2560` for wide dashboards). |
| `--scope "<selector>"` | Restrict DOM measurement to the changed surface/component so unchanged app-shell chrome never skews counts. |
| `--theme light\|dark` | Emulate `prefers-color-scheme`. For apps storing theme in `localStorage`, combine with `--local-storage theme=dark`. Run **both light and dark** if the product ships both. |
| `--screenshots <dir>` | Writes both **clean** (`w390.png`, `w1440.png`, `*-full.png`) and **annotated** (`*-marked.png`) renders. Inspect clean renders for visual craft and marked renders to locate exact probe nodes. |
| `--json` | Emit structured JSON report to stdout (on Windows PowerShell, pipe to `Out-File -Encoding utf8` or capture from Python `subprocess` — avoid PowerShell `>` which writes UTF-16LE). |
| `--cookie name=value` | Repeatable session cookie for authenticated local/staging URLs. |
| `--local-storage k=v` | Repeatable `localStorage` entry injected before page load on HTTP(S) origins. |
| `--storage-state <file>` | Reuse a Playwright storage state JSON (`cookies` + `origins[].localStorage`) behind auth walls. |
| `--timeout <seconds>` | Page load timeout (default `60s` for slow first-compile dev servers). |

- `audit_cdp.mjs` loads sibling `cognitive-probe.js` from the same `scripts/` folder. Override browser discovery with `CHROMIUM_PATH=/path/to/chrome` if needed.

## 3. Reading the Report & Noise Filter (Before Quoting Any Count)

A raw DOM sweep flags false positives on legitimate inline text links or intentionally muted decorative captions. Before citing any number in an audit report:

1. **Inline prose link != interactive control:** an inline link at `21px` line height inside running prose is valid; a `30px` standalone pill button, filter chip, or nav action is not. Separate `touchTargets.under44` into **interactive controls** (`button`, `[role="button"]`, `input`, `select`, nav links) vs inline prose `<a>`.
2. **Exclude unchanged host chrome:** pass `--scope` around the modified surface so third-party wrappers or unchanged nav bars do not inflate findings.
3. **Quote scope & filter explicitly:** report e.g. *"390px scoped to `main`: 0 APCA failures, 0 standalone controls < 44px (2 inline prose links excluded), 0px horizontal overflow, `maxCardDepth = 2`."*
4. **Bubble level, not judge:** probe numbers diagnose mechanical friction; a deliberate, motivated product decision (e.g., dense expert table rows on desktop pointer view, or intentional disabled state at `Lc 30`) outranks a blind heuristic flag.

## 4. APCA + WCAG 2.1 AA Compliance Split

APCA (`|Lc|`) excels at judging real perceptual legibility (especially dark mode, small labels, and muted surfaces), while **WCAG 2.1 AA** (`>= 4.5:1` normal text, `>= 3:1` large text & UI borders) remains the legal and accessibility compliance standard. When formal accessibility compliance applies, run both (`scripts/audit_cdp.mjs` for rendered APCA/DOM + a WCAG token check) and report both outcomes explicitly.
