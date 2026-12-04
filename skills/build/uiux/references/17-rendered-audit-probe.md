# Rendered Browser Audit Probe (Measure, Do Not Grep)

Use this reference when **auditing** a live UI with real browser numbers instead of adjectives. Static source scans catch copy tells and gradient/font patterns, but they cannot measure real composited contrast, actual hit areas, line measure, or visual clipping. Measure those on the rendered DOM.

## 1. What Is Measured (and Minimum Floors)

| Metric | Floor / Threshold | Why |
| :--- | :--- | :--- |
| **APCA Contrast (`Lc`)** | **≥ 60** on 16px body text; **≥ 75** on `<14px` text & controls; **≥ 15** (`dL* ≥ 12`) on container/input borders | WCAG 2 contrast ratios under-report dark-mode halation; APCA models perceptual legibility |
| **Effective Touch Area** | **≥ 44×44 px** at phone widths (`<= 520px`); **≥ 24×24 px** on pointer desktop | Checked via `elementFromPoint` on rendered pixels, not guessed from CSS declarations |
| **Prose Measure** | **45–75 characters** per line | Lines past ~90ch cause return-sweep tracking errors |
| **Horizontal Overflow** | **0 px** (negative = legitimate inner scroll container) | Catches mobile clipping cleanly |
| **Outline & Hierarchy** | Single `H1` + clean heading ratio without skipped levels | Preserves pre-attentive scan order and screen-reader structure |
| **Card Nesting & Repetition** | Track `maxCardDepth` (`cog/carditis`) and unintentional repeated figures (`cog/echo`) | Surfaces container clutter and redundant cross-region noise |

## 2. Noise Filter (Before Quoting Any Count)

A raw DOM sweep flags false positives on legitimate prose links. Before citing a count:
- **Inline prose link != interactive control:** an inline link at 21px line height inside running prose is valid; a 30px standalone button is not. Count only interactive controls (`button`, `[role="button"]`, inputs, standalone nav links).
- **Exclude unchanged host chrome:** pass `--scope "<css-selector>"` around the modified component/surface so outer shell chrome does not skew counts.
- **Quote filtered counts explicitly:** always state what scope and control filter produced the number.

## 3. APCA Does Not Replace WCAG

APCA excels at judging perceptual design quality, while **WCAG 2.1 AA** remains the legal and accessibility compliance standard. When compliance is required, run both checks (`scripts/audit_cdp.mjs` for APCA/DOM and `validate_brief.py` or a WCAG token checker) and report each explicitly.

## 4. Running the Zero-Dependency CDP Probe

Requires Node 22+ and local Chrome, Chromium, or Edge (zero npm dependencies):

```sh
node scripts/audit_cdp.mjs <url-or-html-file> \
  --widths 390,1440 \
  --scope "main" \
  --theme dark \
  --screenshots ./audit-shots \
  --json > audit.json
```

- `audit_cdp.mjs` loads sibling `cognitive-probe.js` from the same `scripts/` folder.
- Always measure **at least two widths** (`390` touch-emulated mobile and `1440` desktop) — a single desktop pass hides mobile input/target bugs.
- Behind auth walls, pass `--cookie name=value`, `--storage-state <playwright-state.json>`, or `--local-storage key=value`.
- Always inspect the **clean** PNG screenshots alongside `-marked.png` — treat probe output as a bubble level, not a judge: a deliberate, motivated design choice outranks a heuristic note.
