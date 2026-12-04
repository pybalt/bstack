# Cognitive Load Architecture, 5 Layers, MAYA & `cog/*` Traps

A screen taxes a person twice: once for the real task (*intrinsic load*), and once for how the interface presents it (*extraneous load*). Eliminate the second tax without flattening the product's visual identity.

---

## 1. The Five Layers (Diagnose Deepest Cause First)

Every UI friction belongs to one of five layers. Diagnose bottom-up (`1 -> 5`) and repair at the **deepest open layer** — fixing padding on Layer 5 never cures a broken Layer 1 fact or Layer 2 context-switch:

| Layer | Owns | Typical Friction | Open by Default? |
| :--- | :--- | :--- | :--- |
| **1. Content** | Facts, numbers, baselines, units, domain nouns, microcopy, error honesty | Unanchored metrics (`+500%` without period/base), jargon, synonym drift, AI copy slop, redundant blurbs | Always open |
| **2. Structure** | Reading order, `First glance / Scroll / On-demand` 3-layer disclosure, single statement per fact, decision co-location | Competing CTAs, accidental cross-region echo, modal/tab ping-pong (`context-switch`), `> 4 ± 1` unfamiliar peer chunks | Open in audits & redesigns |
| **3. Form & Interaction** | Object silhouettes, semantic controls, all 8 states, Undo-first recovery, latency feedback | Identical card clones across entity types, status/action toggle collision, disappearing placeholders, routine `"Are you sure?"` modals | Open in audits & redesigns |
| **4. Visual language** | Brand palette, typography voice, light/surface materials, 1–2 functional signatures | Generic AI templates, theme cosplay distorting controls, pure `#000` OLED halation | **Closed** on existing products unless explicitly opened |
| **5. Polish** | APCA contrast (`|Lc|`), spacing rhythm, optical alignment, responsive scale, motion timing | Hit areas `< 44px` touch / `< 24px` pointer, text `< 12px`, `>= 2px` edge drift, horizontal overflow | Always open |

- **Preserve existing identity:** *"Existing visual language stays closed"* unless the owner explicitly opens it. Most high-impact UX upgrades live in **Content**, **Structure**, and **Form & Interaction** while respecting the product's existing palette and typography.

### Opening Visual Language: Abduction-2 & MAYA Framing
When Visual language **is** open (greenfield build or approved restyle), treat **clarity** (zero extraneous effort) and **character** (MAYA — Hekkert et al., 2003: *"Most Advanced, Yet Acceptable"*) as separate axes. Keep atomic controls conventional and place originality into spatial architecture, light, materials, typography voice, and 1–2 functional signatures.

Before picking any layout, write 4 domain-framing lines (**Abduction-2** reframing — Clemen Lavrsen & Daalhuizen, DRS 2024; Dorst, 2015):

```text
Domain:      3-5 tangible objects, materials, tools, or rhythms from this product's real world
Color world: natural surfaces, light source, and 1 deliberate commitment accent
Signature:   1 visual or spatial element unique to this product that actively helps users orient
Rejecting:   3 category defaults, each paired with its domain-native replacement
```

**4 Pre-Delivery Checks (when Visual language is open):**
1. **Swap:** replace the typeface with system default and layout with sidebar + card grid; if nothing of the product's soul breaks, sharpen the framing.
2. **Squint (~4px blur):** starting point, region boundaries, and primary action stay unmistakable; no decoration shouts louder than the task.
3. **Signature:** point to where the signature actively helps orientation (not wallpaper).
4. **Motive:** every bold choice has a stateable reason; cut unmotivated defaults, protect deliberate craft.

---

## 2. Six Mechanisms That Tire Readers (Empirical Limits & Exceptions)

| Mechanism | Cognitive Law & Empirical Floor | Key Exception / Nuance |
| :--- | :--- | :--- |
| **1. Hunting** | **Pre-Attentive Pop-Out** (Treisman & Gelade; Ware; Leiva et al., 2020): parallel detection `< 250ms` requires **1 isolated channel** (luminance, single accent, scale, or isolation). Establish hierarchy in grayscale first (`~60%` canvas / `~30%` surface / `~10%` accent, plus 1 accent per micro-fragment). | Separate ranks across **size + weight + luminance** simultaneously; never stack competing badges or autonomous loops. |
| **2. Holding** | **Working Memory** (Cowan, 2001): active focus holds **`4 ± 1` unfamiliar peer chunks** (not `7 ± 2`). **Split-Attention Effect** (Sweller): detached legends, faraway units, and modal ping-pong overload working memory. | **Hick-Hyman Exception (Seow, 2005):** the `log2(n+1)` penalty flattens for **familiar, ordered, or searchable lists/tables** (country pickers, alphabetical tables, `Cmd+K` palettes). Do not artificially split expert tables into tiny pages. |
| **3. Re-checking** | **Redundancy Effect** (Sweller) & **Coherence** (Mayer): unintended repetition of totals, alerts, or controls across adjacent regions forces users to verify whether copies agree. | Intentional primary+sticky status pairing (e.g., live cart badge + checkout summary) is distinct from accidental echo. |
| **4. Decoding** | **Direct Manipulation** (Hutchins, Hollan & Norman) & **Worked-Example Effect** (Sweller): jargon, unanchored `%`, raw formulas, and non-universal icons add `~500ms` decoding friction per element. | Use 1:1 user domain nouns, pair non-universal icons with text labels, and replace blank empty states with worked examples. |
| **5. Guessing** | **Information Foraging / Scent** (Pirolli & Card, 1999) & **Single Locus of Attention** (Raskin, 2000): progressive disclosure reduces load *only* when triggers broadcast strong scent (verb, count, preview). | Keep secondary utilities in contextual overlays/drawers with specific labels instead of permanent sidebar squatting or vague `...` / `More` links. |
| **6. Straining** | **Positive Polarity Advantage** (Piepenbrock et al., 2013–2014), **APCA `|Lc|`**, **Palmer & Rock Grouping**, **Rosenholtz / Miniukovich Complexity**: dark mode lowers visual acuity as font size shrinks; nested borders raise contour congestion; lines past `75ch` break return sweeps. | **Dark-mode compensation:** body `>= 14–15px` (`1.55–1.65` line-height), off-white ink on deep charcoal (never `#FFF` on `#000`), elevation via **stepped OKLCH lightness planes (`+4–6%`, `+8–10%`)**, and input/module borders **`>= Lc 15`** (`dL* >= 12`). |

### APCA Perceptual Contrast Reference (`|Lc|`)

| `|Lc|` Floor | Applies To |
| :---: | :--- |
| **90** | Fluent long-form body copy (`14–16px` normal) |
| **75** | Minimum for body copy and **any text under `14px`** |
| **60** | Labels `>= 14px`, secondary readable metadata, nav links, subheadings |
| **45** | Large display headlines (`>= 24px` bold / `>= 36px` normal) & detailed icons |
| **30** | Disabled controls and purely non-decision metadata |
| **15** | Minimum visible non-text structural boundary (`< Lc 15` reads as invisible) |

---

## 3. Empirical LLM UI Traps (`cog/*` — All 30 IDs)

Cite exact `cog/*` IDs during audits and redesigns. Never treat them as blind overrides over an owner's deliberate product signature.

### Layer 1 — Content Traps

| ID | Symptom | Cognitive Cost | Positive Replacement |
| :--- | :--- | :--- | :--- |
| `cog/self-explaining-ui` | Paragraphs beneath headings explaining how the screen works, subtitles echoing titles, labels on self-identifying values (`Date: 22 Nov 2026`), stacked kickers, or tool greetings (`"Good morning!"`) in the `H1` slot. | Redundancy Effect (Sweller); slows Layer-Cake scanning and wastes the top hierarchy tier. | Let plain headings, self-evident controls, and self-identifying values speak; cut filler copy and greetings. |
| `cog/unanchored-figure` | Numbers or deltas shown without baseline, period, unit, or target (`+500%`, `142`, nightly price hiding mandatory fees). | Forces decoding and false anchoring; reader cannot judge good vs bad. | Anchor figures with baseline, unit, period, or all-in totals; pair `%` deltas with absolute figures. |
| `cog/jargon-wall` | Internal schema names, unexplained acronyms, raw formulas, or mixed synonyms (`team` vs `workspace`) for one concept. | Raises decoding load and fractures mental models. | Use 1:1 user domain nouns across every view; tuck formulas behind an on-demand cue. |
| `cog/ai-copy-slop` | Generic fluff, inflated verbs, self-congratulatory virtue words (*calm, thoughtful*), invented proof figures, or stock shapes. | Erodes trust and forces readers to hunt through noise (`20-interactions-flows-and-copy.md`). | State concrete mechanisms, actions, or verified facts in plain active voice. |
| `cog/ambiguous-icon` | Non-universal or lookalike icons (competing Share icons, heart vs bookmark, paperclip vs link) standing alone without text. | Adds `~500ms` decoding latency and misclicks where no universal metaphor exists. | Pair non-universal icons with concise text labels (`Save` / `Saved`), or use text alone. |

### Layer 2 — Structure Traps

| ID | Symptom | Cognitive Cost | Positive Replacement |
| :--- | :--- | :--- | :--- |
| `cog/flat-hierarchy` | Headings, values, labels, and body sit too close in size, weight, and luminance; nothing wins a squint. | Zero pre-attentive entry point (Treisman/Ware); triggers *Hunting*. | Separate tiers across size, weight, and luminance together; quiet secondary metadata. |
| `cog/competing-salience` | Multiple filled bright buttons, loud badges, or floating chips over thumbnails competing inside one decision zone. | Attention dilution and slow serial search (*"if everything pops, nothing does"*). | Commit to 1 primary filled CTA per decision zone and `~10%` accent budget; calm surfaces behind active work. |
| `cog/echo` | Same fact, price, status, or alert repeated unintentionally across adjacent blocks of one view. | Forces *Re-checking* to verify agreement; wastes viewport space. | State each fact once at its authoritative location (deliberate emphasis pairing excluded). |
| `cog/volume-anxiety` | Greeting users with raw daunting counts (*"51 pending items"*), 15+ equal-weight filter pills, 20 KPI tiles, or 30-field forms. | Working-memory overload (`> 4 ± 1` unfamiliar peer chunks, Cowan) drives abandonment. | Lead with the single next block or critical exceptions (`<= 4` at first glance); disclose breadth via scroll/on-demand. |
| `cog/false-grouping` | Items arranged by what fills a symmetric grid rather than by the shared decision they serve. | Forces readers to jump across unrelated blocks to finish one task. | Group by shared decision and sequence; separate unrelated decisions with clear whitespace or region steps. |
| `cog/context-switch` | Users jump across modals, tabs, or separate records to gather facts needed for a single comparison/decision. | Multiplies cross-screen *Holding* load and error rate. | Co-locate list, map/comparison, and detail calculator in one workspace (side inspector on desktop, bottom-sheet peek on mobile). |
| `cog/widget-squatting` | Secondary on-demand utilities (help chat, long logs, settings, secondary queues) occupying permanent main-canvas columns. | Fractures single *locus of attention* (Raskin) and bloats visual complexity. | Move secondary utilities to contextual drawers, popovers, or labeled floating triggers with clear *scent*. |
| `cog/mystery-trigger` | Vague `...` menus, unlabeled icons, or generic `"More"` links hiding real actions or detail. | Weak *information scent* (Pirolli & Card) causes hesitation and pogo-sticking. | Label triggers with specific verbs, counts, or previews (`Inspect stay`, `14 filters`). |
| `cog/label-value-gap` | Labels, units, legends, or form errors placed far from the value, line series, or input they describe. | Split-Attention Effect (Sweller); forces repetitive eye travel (*Holding*). | Couple labels, units, inline errors, and direct chart callouts right beside their targets. |
| `cog/wrong-layer-fix` | Polishing padding/colors when the real failure lives in Content or Structure — or restyling a product whose bug is minor polish. | Leaves root load intact or destroys working brand identity for nothing. | Diagnose across all 5 layers and repair at the deepest layer causing friction. |

### Layer 3 — Form & Interaction Traps

| ID | Symptom | Cognitive Cost | Positive Replacement |
| :--- | :--- | :--- | :--- |
| `cog/feature-homogenization` | Distinct domain objects (metrics, task queues, schedules, alerts) drawn with identical card clones, or generic KPI/chat placeholders instead of the real domain artifact. | Forces reading to tell object types apart; weakens mental models (Norman). | Give each entity class a purpose-shaped silhouette matching its real job and domain artifact. |
| `cog/status-action-collision` | Single-icon two-state toggle where the user cannot tell if the icon shows *current state* or *what clicking will do*. | Micro-hesitation and accidental inverse toggles under pressure. | Decouple status readout from action trigger, or pair unambiguous color + shape + verb/state label. |
| `cog/placeholder-trap` | Disappearing placeholders used as labels/format rules, premature errors on keystroke 1, distant error banners, or wiping typed input on failure. | Recall over recognition + Split-Attention (NN/g). | Visible bound `<label>`, external helper text, intent-matched inline errors beside the field, preserve input. |
| `cog/interaction-dead-ends` | `<div onClick>` lacking keyboard/focus, nested interactive buttons (invalid HTML), missing loading/empty/error states, hover-only essential data, or switches requiring Save. | Breaks the *Act* and *Learn* stages of the interaction loop. | Native semantic controls, `< 100ms` press feedback, visible `:focus-visible`, all 8 states, zero hover-only essentials. |
| `cog/silent-mode-trap` | Unguarded single-press toggles altering core behavior without persistent mode feedback, or routine `"Are you sure?"` modals replacing Undo. | Triggers panic on accidental toggles and click-through fatigue on routine edits. | Surface persistent mode indicators; replace routine confirmation dialogs with instant **Undo** or timed recovery buffers. |
| `cog/color-only` | Status, trend, or error state conveyed strictly via color hue without text, icon, shape, or sign. | Fails colorblind users (~8% red-green CVD) and grayscale/glare viewing. | Pair every semantic color with an explicit label, icon, symbol, or line/fill pattern. |
| `cog/chart-mismatch` | Pie charts for fine/multi-slice comparisons, non-zero bar baselines, 3D distortion, dual Y-axes, or heavy table grids burying data. | Perceptual distortion (Cleveland & McGill / Knaflic) and chartjunk clutter. | Match encoding to comparison task; zero bar baselines; direct labels; Gray + 1 Accent (`19-dashboards-and-tables.md`). |

### Layer 4 — Visual Language Traps

| ID | Symptom | Cognitive / Brand Cost | Positive Replacement |
| :--- | :--- | :--- | :--- |
| `cog/template-slop` | Unmotivated AI defaults: left-colored alert stripes, purple-blue gradients, metadata pill spam, cloned 3-icon-in-tinted-square rows, fake browser/terminal frames, emoji as icons, or decorative dot grids behind live UI text. | Signals generic generation and competes visually with readable content. | Replace unmotivated defaults with flat domain-native surfaces, calm backgrounds behind live UI, shadows only on floating layers, and calibrated SVG icons. |
| `cog/theme-cosplay` | Literal sci-fi/playful jargon, decorative wallpaper behind active work, or distorted canonical controls (round multi-select checkboxes) forced for visual theming. | Breaks MAYA typicality, professional trust, and learned control mental models. | Express brand through materials, light, typography, and safe-surface craft while keeping controls and copy conventional. |

### Layer 5 — Polish Traps

| ID | Symptom | Cognitive Cost | Positive Replacement |
| :--- | :--- | :--- | :--- |
| `cog/carditis` | Borders, backgrounds, and shadows nested 3+ levels deep (`maxCardDepth >= 3`) around small items that belong together. | High contour congestion and edge density (Rosenholtz; Palmer & Rock). | Group inside modules by proximity; use one clean separation mechanism (tonal plane, hairline rule, or space) between outer regions; reserve shadows for floating layers. |
| `cog/invisible-boundaries` | Over-correction against carditis: ultra-faint borders (`< Lc 15`) or zero tonal separation between dark panels and inputs. | Broken Figure-Ground; controls and inputs melt into the canvas. | Use stepped OKLCH lightness planes and visible borders at `>= Lc 15` (`dL* >= 12`). |
| `cog/low-contrast` | Body copy or small labels below APCA legibility minimums (`< Lc 75` body/`< 14px`, `< Lc 60` larger labels). | Visual *Straining* and slower reading speed. | Lift contrast using product tokens or adjust size/weight; escalate if fixing breaks visual hierarchy. |
| `cog/dark-halation` | Pure `#FFFFFF` text on `#000000` canvas (halation + OLED scroll smearing), or dense `< 14px` light-on-dark body copy. | Retinal blooming, OLED pixel wake smearing, and lower acuity in negative polarity (Piepenbrock). | Pair soft off-white ink with deep charcoal surfaces (`#0B0C10`–`#121318`), `>= 14–15px` body copy, and relaxed line-height (`1.55–1.65`). |
| `cog/small-target` | Interactive controls below `44×44px` effective hit area on touch (`<= 520px`) or `< 24×24px` on pointer desktop. | Motor friction and mis-taps (Fitts's Law). | Expand native hit areas (or coarse-pointer padding) without bloating visual chrome. |
| `cog/competing-motion` | Multiple autonomous animations looping on one screen, or slow entrance animations delaying keyboard/frequent work controls. | Peripheral distraction (*Hunting*) and cumulative latency tax. | Cap autonomous motion to one loop per viewport (pausable `> 5s`); open keyboard/frequent menus instantaneously (`10-motion-principles.md`). |
| `cog/optical-misalignment` | Edges or toolbar icons drifting by `>= 2px`, off-center button icons, mismatched same-row heights, hover borders shifting layout, or raw Unicode arrows inside buttons. | Extra alignment axes and micro-shifts raise visual entropy (Miniukovich). | Align via shared inset tokens, matched row heights, `tabular-nums`, concentric radii (`outer ≈ inner + pad`), stable hover borders, and calibrated SVG icons. |
| `cog/viewport-scale-drift` | Horizontal overflow, clipped text, stretched prose (`> 75ch`), fold-sliced previews, or shrinking text/padding below floors to cram content. | Breaks scanning rhythm across `390px`, `1440px`, and `2560px` viewports. | Cap prose at `45–75ch`, cut/split overflowing sections rather than shrinking below minimums, and verify real renders via `scripts/audit_cdp.mjs`. |
