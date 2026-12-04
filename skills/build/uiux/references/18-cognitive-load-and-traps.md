# Cognitive Load Architecture, 5 Layers & `cog/*` Traps

A screen taxes a person twice: once for the real task, and once for how the interface presents it. Eliminate that second (extraneous) tax without flattening the product's visual identity.

## 1. The Five Layers (Fix Root Cause First)

Diagnose from deepest cause outward, and repair at the deepest open layer:

| Layer | Owns | Typical Friction |
| :--- | :--- | :--- |
| **1. Content** | Facts, numbers, baselines, units, domain nouns, microcopy | Unanchored metrics (`+500%` without period/base), jargon, synonym drift, AI copy slop |
| **2. Structure** | Reading order, `First glance / Scroll / On-demand` 3-layer disclosure, single statement per fact, decision co-location | Competing CTAs, accidental duplication, modal/tab ping-pong (`context-switch`), `> 4 ± 1` unfamiliar peer chunks |
| **3. Form & Interaction** | Object silhouettes, semantic controls, all 8 states, Undo-first recovery, immediate latency feedback | Card homogenization, status/action collision on icon toggles, disappearing placeholders, nag modals |
| **4. Visual language** | Brand palette, typography, light/surface materials, 1–2 functional signatures | Generic templates, distorted controls, `#000` OLED halation |
| **5. Polish** | APCA contrast (`Lc`), spacing rhythm, optical alignment, responsive scale, motion timing | Small hit areas (`< 44px` touch), text `< 12px`, `2px+` edge drift |

- **Preserve existing identity:** *"Existing visual language stays closed"* unless the owner explicitly opens it. Most UX fixes belong in **Content** and **Structure**, not restyling colors.
- **MAYA Framing (when Visual language IS open):** State 4 lines first (*Domain materials*, *Color world + 1 deliberate accent*, *1–2 functional signatures*, *Rejecting 3 category defaults*).

## 2. Six Mechanisms That Tire Readers

1. **Hunting:** nothing wins a squint; multiple equal-weight elements or looping animations shout at once.
2. **Holding:** working-memory overload (`> 4 ± 1` unfamiliar peer chunks; ordered lists and expert tables exempt), detached legends, or forcing users across modals/tabs to assemble one decision.
3. **Re-checking:** the same status or total repeated unintentionally across regions, forcing users to verify agreement.
4. **Decoding:** jargon, unanchored numbers, unlabeled non-universal icons, or charts mismatched to the comparison.
5. **Guessing:** weak *information scent* on triggers (`...` / `More`), ambiguous icon-only toggles, or silent mode switches.
6. **Straining:** faint APCA contrast (`< Lc 75` small text / `< Lc 60` body), `< 12px` labels, `< 44px` touch targets, dark-mode halation, or prose past `75ch`.

## 3. Empirical LLM UI Traps (`cog/*`)

### Content Traps
- **`cog/self-explaining-ui`:** Explanatory blurbs beneath headings, subtitles echoing titles, redundant `Date:` labels, stacked kickers, or tool greetings in the `H1` slot → cut filler copy; let clear headings and self-identifying values speak.
- **`cog/unanchored-figure`:** Teaser nightly prices hiding mandatory fees, or raw `%` deltas without baseline/period → show all-in totals and anchor deltas with absolute numbers, units, and review/sample counts.
- **`cog/jargon-wall`:** Internal schema names or mixed synonyms (`team` vs `workspace`) → use 1:1 user domain nouns; tuck formulas on demand.
- **`cog/ai-copy-slop`:** Generic virtue words or fabricated claims → state real actions/facts in plain active voice.
- **`cog/ambiguous-icon`:** Non-universal icon standing alone (`♥/♡`, lookalike share/link icons) → pair icon with explicit text label (`Save` / `Saved`).

### Structure & Form Traps
- **`cog/flat-hierarchy`:** Missing `H1` or small size/weight separation → separate tiers across size, weight, and luminance simultaneously.
- **`cog/competing-salience`:** Multiple filled primary buttons or floating pill badges fighting over thumbnails → commit to 1 primary filled CTA per decision zone and ~10% accent budget.
- **`cog/echo`:** Same price, count, or status duplicated awkwardly across adjacent panels → state authoritatively once (deliberate emphasis pairing excluded).
- **`cog/volume-anxiety`:** Greeting users with 15+ equal-weight filter pills or 20 dashboard tiles → lead with decision-relevant groups (`<= 4` at first glance); move long tails to scroll/on-demand.
- **`cog/false-grouping` & `cog/context-switch`:** Grouping by symmetric tiles rather than shared decision, or forcing modal open/close loops to compare options → co-locate list, comparison/map, and detail calculator in one workspace on desktop (and a bottom-sheet peek on mobile).
- **`cog/widget-squatting` & `cog/mystery-trigger`:** Permanent sidebar noise or vague `More` triggers → move secondary utilities to labeled triggers showing concrete *scent* (`Inspect stay`, counts, previews).
- **`cog/label-value-gap`:** Detached legends, faraway units, or form errors distant from fields → place labels, units, direct chart labels, and inline errors right beside targets.
- **`cog/wrong-layer-fix`:** Polishing padding when the real failure is Content or Structure.
- **`cog/feature-homogenization`:** Identical card clones across distinct object types → give each entity class a purpose-shaped silhouette.
- **`cog/status-action-collision` & `cog/silent-mode-trap`:** Ambiguous icon-only toggles or nag confirmation dialogs → use explicit verb/state labels (`Save` / `Saved`) and instant **Undo** recovery instead of routine `"Are you sure?"` modals.
- **`cog/placeholder-trap` & `cog/interaction-dead-ends`:** Missing visible `<label>`, `<div role="button">` nesting other buttons (invalid HTML), hover-only essential data, or missing empty/error states → bind native visible `<label>`s, never nest interactive elements, and expose keyboard focus everywhere.
- **`cog/color-only` & `cog/chart-mismatch`:** Hue-only status or 3D/pie distortion → pair color with text/pattern and match chart geometry to task (`19-dashboards-and-tables.md`).

### Visual & Polish Traps
- **`cog/template-slop` & `cog/theme-cosplay`:** Unmotivated left-rails, gradient bloat, metadata pill spam, or round checkboxes → replace with flat domain surfaces and standard control geometry.
- **`cog/carditis` vs `cog/invisible-boundaries`:** Nesting borders 3+ levels deep (`maxCardDepth >= 3`) OR letting inputs melt into backgrounds (`border Lc < 15` / `dL* < 12`) → separate outer regions cleanly with one boundary mechanism while keeping inputs crisp (`>= Lc 15`).
- **`cog/low-contrast`, `cog/dark-halation`, `cog/small-target`, `cog/optical-misalignment`, `cog/viewport-scale-drift`:** Enforce APCA `Lc` floors, non-pure `#0C0D10` dark surfaces, `>= 44×44px` touch targets, `tabular-nums`, and multi-width (`390px` + `1440px`) render checks via `scripts/audit_cdp.mjs`.
