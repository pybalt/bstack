# Forms, Onboarding, Interactions, AI-Hybrid Flows & UI Copy (`unslop`)

Load this reference when designing, building, or auditing multi-field forms, onboarding, empty states, complex interactive controls, recovery/loading flows, AI-assisted hybrid interfaces, or **any interface text and microcopy**.

---

## Part 1 — Forms & Transactional Flows (NN/g 4 Principles)

Every form field imposes four taxes: interpretation, memory retrieval, formatting, and decision effort.

| Principle | Operational Rules |
| :--- | :--- |
| **1. Structure** *(zero scan ambiguity)* | Single-column layout by default so visual, `Tab`, and screen-reader orders match (pair horizontally *only* for inseparable micro-groups like `MM / YY` or `City / State / ZIP`). Chunk related fields under plain headings with tight internal gaps and wider section gaps. Sequence conversationally: easy/familiar -> high priority -> dependent (e.g., postal code before auto-filled city) -> complex -> sensitive (ask financial/personal info after trust is earned). Split flows `> 6–8` fields into focused steps or conditional branches. |
| **2. Transparency** *(no uncertainty)* | Before multi-minute flows, state estimated time, required items, and whether progress auto-saves. Cut unnecessary optional fields first; mark only the rarer type (`(optional)` when most are required) rather than stamping `*` on every label. Show one persistent progress indicator — never duplicate progress bars across regions. |
| **3. Clarity** *(zero guesswork)* | Plain user-world language; affirmative phrasing on checkboxes/toggles (*"Send weekly digest"*); one ask per question. Place format examples **outside** the input (`DD/MM/YYYY`) and size field width proportionally to expected input length. Keep atomic controls conventional: radios = single choice, checkboxes = multi-choice, switches = instant effect (no separate Save click). |
| **4. Support** *(prevent first, recover inline)* | Visible bound `<label>` + external helper text — never use disappearing placeholders as labels or format rules (`cog/placeholder-trap`). Prefer proactive constraints (pickers, steppers, masks, smart defaults, `inputmode="numeric"`) and **silent normalization** for harmless slips (e.g., trimming whitespace or rolling `"June 31"` with quiet override). **Intent-matched validation:** validate open-ended formats (email, URL) **on blur/submit** (never scream mid-typing) and clear live while fixing; validate bounded rules (password criteria, handle availability) **per keystroke** so completion registers immediately. Place inline errors directly beside the field (`aria-invalid` + `aria-describedby`) and **preserve all typed input**. |

---

## Part 2 — Onboarding, Empty States & Interaction Ergonomics

### Onboarding & 5-Cause Empty States
- **Constraint-based zero-text onboarding:** teach core mechanics by constraining the initial state so the single valid first move is self-evident through action (an editable starter workspace or single enabled first move) instead of modal tutorial walls users rage-click past.
- **Just-in-time intent-mismatch prompts:** surface helper cues only when user behavior signals a slip (*"You wrote 'attached' without attaching a file"*) or a repetitive clumsy fallback.
- **5-Cause Empty States (never conflate causes!):**
  1. **First use:** ghost-row scaffolding or worked example + 1 primary action.
  2. **User-cleared:** calm done state (`"All caught up"`).
  3. **Zero search results:** explain why empty + concrete widening/reset action.
  4. **Active filters hiding matches:** state filters are active + 1-click `"Clear filters"` (never lie with `"No items yet"`).
  5. **Load / permission failure:** honest cause + retry or access-request path.
- **Kill volume anxiety & expert over-scaffolding:** lead newcomers with the single next block and time cost (*"Company details · ~4 min"*) rather than *"51 pending items"*; never trap repeat users in unskippable tours, missing `Esc` dismiss, or missing batch actions.

### The 5-Stage Interaction Loop
Verify every meaningful action against all five stages:
1. **Perceive (*"What am I seeing?"*):** location, active filters/selections, loading state visible.
2. **Interpret (*"What does this mean?"*):** plain labels, units, domain context, unmistakable control identity.
3. **Decide (*"What can I do next?"*):** one dominant primary CTA, bounded unfamiliar peer choices, clear consequence before destructive actions.
4. **Act (*"How do I do it?"*):** obvious signifiers, reachable hit targets (`>= 44×44px` touch / `>= 24×24px` pointer), keyboard `Enter`/`Esc` support.
5. **Learn (*"Did it work?"*):** press response `< 100ms`, state transition `< 400ms` (or honest progress), reversible undo or actionable recovery.

### Decouple Status from Action
Single-icon two-state toggles (a lone mic, lock, or heart) force hesitation: *"does this show current state or what clicking will do?"* Either separate the status readout from the action trigger, or pair unambiguous color + shape + explicit verb/state label (`Save` / `Saved`). Never leave unguarded single-press mode switches without unmistakable persistent mode feedback (`cog/silent-mode-trap`).

### Consequentiality-Scaled Recovery (Undo Beats `"Are You Sure?"`)
Match friction strictly to reversibility:
- **Routine reversible actions:** zero confirmation dialogs. Use optimistic updates, press-to-arm / drag-away-to-cancel buttons, and undoable transient state (including `Cmd+Z` after an accidental multi-selection deselect).
- **High-regret reversible actions (deletes, sends):** prefer **timed recovery buffers** (`5–30s` Undo Send) and **auto-expiring trash/limbo** (`30–60` days) over routine `"Are you sure?"` modals users click through blindly.
- **Irreversible destruction:** use deliberate action-blocking friction (typing the exact resource name to enable `Delete`), naming the object, count, and permanent consequence explicitly.

### Stakes-Calibrated Latency & Power-Tool Micro-Ergonomics
- **Low-stakes frequent edits:** optimistic local-first updates + speculative pre-execution on high-probability intent (pre-uploading media while typing a caption).
- **High-stakes irreversible commits (payments, transfers):** never flash to done in `< 200ms` (feels like a dropped click); show a brief `~1s` reassurance or explicit confirmation receipt to prevent duplicate submissions.
- **Waits past `400ms`:** prefer **structural skeletons** mirroring final layout (prevents layout shock), occupied-time stage copy, and **honest rolling-window (~10s) progress** over bare spinners or fake smooth bars.
- **Zero-Enter for frequent controls:** suppress entrance animations on keyboard-invoked commands (`Cmd+K`) and high-repetition menus (aligns with `10-motion-principles.md` frequency gate).
- **Pointer & menu micro-craft:**
  - Compute **safe-triangle hover geometry** for diagonal pointer paths into nested submenus.
  - **Defer re-sorting** inside open pickers until close so hit targets never jump mid-click; pre-focus picker search inputs.
  - Anchor collapse toggles **above** expanded lists so dismissing needs zero scrolling.
  - Use **tooltip warm-up + `0ms` adjacent scrubbing** across icon toolbars; map logarithmic human senses (volume, brightness) exponentially onto linear sliders.
  - Route notifications across **3 temporal horizons** — Immediate (~1 min critical interrupt), Near-Term (~1 hr tray), and Async (1+ day persistent inbox) — never broadcast everything as an urgent toast/banner.

### AI-Era Hybrid UX ("Fuzzy Input, Spatial Control")
Direct manipulation wins on habitual, bounded tasks (spatial anchors + muscle memory), while natural language lowers *input* friction for irregular or multi-step work — pure chat walls fail at *output* for complex workflows (linear reading + verification anxiety):
- **Anchored hybrid UI:** keep a stable spatial scaffold (canvas, table, inspector, live preview) so the user keeps overview and direct-manipulation agency while delegating complex steps in natural language.
- **Recognition over blank-box recall:** anchor AI triggers to the active selection; offer scoped presets, clickable domain examples, or 2–3 visual variants instead of a bare blank prompt box.
- **Intent-first output & direct recovery:** stream longer reasoning output, summarize agent work by *intent* and meaningful changed counts (not raw log dumps), and land AI outputs as directly editable native primitives so users fix small flaws in one click instead of re-prompting.

---

## Part 3 — UI Copy, Microcopy & Anti-Slop Writing (`unslop`)

Words live in **Layer 1 (Content)** — the deepest source of cognitive load. Every extra clause, vague CTA, or AI flourish forces reading where the interface should simply be understood.

### 1. Copy Triage & Leave-It-Alone Test
1. **Blank or AI slop:** draft cleanly from real facts in the brief and product.
2. **Real human voice present:** preserve the author's vocabulary, positioning, and cadence (never "upgrade" `"stuff"` to `"solutions"` or `"ship"` to `"deploy"`); fix only buried leads, vague triggers, and AI-tell clusters.
3. **Point edit:** touch only the requested text and immediate adjacent fit.
- **Leave-It-Alone test:** revert any copy edit you cannot defend as measurably clearer, shorter, or cleaner.

### 2. Microcopy Precision Rules
- **1:1 domain nouns & Redundancy Cut:** pick **one** noun per concept (`workspace` OR `team`, never both) across every screen. Trim wordy screens in strict order: *(1) second sentences under headings -> (2) card bodies down to 1 concise sentence -> (3) excess peer cards -> (4) text lists already shown by an adjacent visual*.
- **Strong information scent:** buttons, links, and tabs name exact verb + object (*"Export 42 invoices (CSV)"*, *"Pause campaign"*), never `"Submit"`, `"Actions"`, `"Learn more"`, or `"Click here"`. Cap identical primary CTA text at `<= 2` per screen.
- **Inline copy ceiling:** front-load key nouns/verbs; keep inline errors and helper copy at `<= 14 words`.
- **Destructive precision:** **`Delete`** = permanent destruction; **`Remove`** = detach from a list/group. When confirmation is mandatory, state exact object, count, and consequence (`"Delete 3 files?"`) with matching verb buttons (`"Delete files"` / `"Keep files"`), never `"OK"` / `"Cancel"`.
- **Confirmations, errors & truncation:** terse confirmations for routine saves (`"Saved"`); echo verb/object + next step for consequential requests (*"Your request is in. We reply before noon tomorrow."*). Never display raw error codes as primary copy or guess an unknown root cause. Use **middle truncation** (`report..._v2.pdf`) on suffixed/versioned filenames.
- **High-stakes "Plain Zone":** drop humor, puns, and cleverness completely in pricing, checkout, billing, deletion, privacy, and access-loss states — go strictly plain and factual, placing genuine risk-reversal right beside the CTA.
- **Positive copy & Decline-with-Unlock:** for unfamiliar products, lead `H1` with **Category + Buyer/Place** + one real hard fact on screen 1. Replace value-pillar adjectives (*"Crafted with care"*) with observable mechanisms (*"Exports straight to QuickBooks"*). **Never fabricate** percentages, testimonials, customer counts, response times, or stock placeholder names (*Priya, Amara Okafor, Marcus, Kestrel, Halcyon, Lumen, Nimbus*) — write the closest truthful line and tell the owner what proof unlocks the stronger claim. Keep 90% of copy plain and declarative; ration punchy lines to 1–2 per page.

### 3. Cut AI Slop (`unslop` — Gen-1 & Gen-2 Tell Clusters)
Look for **clusters of tells**, never isolated single words, so you strip model residue without flattening real human voice:

- **Gen-1 Tells (Classic Slop):**
  - *Inflated verbs & AI vocabulary:* `delve, elevate, empower, enhance, effortless, fostering, game-changer, harness, holistic, interplay, intricate, landscape (abstract), leverage, meticulous, myriad, next-level, paradigm, pivotal, plethora, reimagine, robust, seamless, showcase, supercharge, synergy, tapestry, testament, transformative, underscore, unleash, unlock, utilize, vibrant` -> replace with `use`, `help`, `is`, `has`, or the real mechanism.
  - *Abstract metaphor nouns:* `substrate, wedge, vector, locus, nexus, bedrock, scaffolding, modality, flywheel, north star, endgame` -> name the concrete object or step.
  - *Stock shapes & hygiene:* `"Not just X, but Y"`, forced rules of three, false ranges (`"from startups to enterprises"`), audience sweeps (`"Whether you're A or B..."`), superficial `-ing` tails (`", ensuring..."`), filler (`"In order to"` -> `"To"`), em-dash chains, boldface overuse, redundant inline-header lists (`**Speed:** Speed improved...`), Title Case headings (prefer sentence case), decorative emojis in headings/bullets.
- **Gen-2 Tells (Subtle Modern Model Habits):**
  - *Self-congratulatory virtue words:* calling the product *honest, calm, quiet, thoughtful, intentional, steady, genuinely, simply* -> prove it with a concrete fact.
  - *Mind-verbs on inanimate UI:* `"The dashboard knows / understands / decides"` -> literal tool verbs (`filters`, `flags`, `sorts`); avoid awkward physical transfers (`"hand the browser a URL"` -> `"the browser fetches the URL"`).
  - *Paragraph-joint tics:* recap openers (`"Now that we've set this up..."`) -> jump straight to the next point; choppy stop-start fragments (`"It used to be manual. Now it's automatic. That saves time."`) -> one tight sentence; spec-sheet passive (`"is configurable"`, `"provides"`) -> state what the user does or gets.
  - *Pressure & vague quantity words:* `easy, simple, quick, just, very, really, significantly, many, often, near-zero, sub-second` -> state the concrete effort (`"one click"`) or exact figure, or cut the claim.
  - *Structural tics:* 3–4 invented KPI strips under the hero; repeated `"X. Y."` fragment headings; stacked negation lists (`"No forms, no setup, no waiting"` — cap at 1 verifiable refusal near a CTA); teaser reveals (`"The result? 3x faster"`); essay headers (`"Overview"`, `"Key Takeaways"`); apologetic `"Sample data"` badges; hand-tuned hero sitting above generic stock error strings.
  - *Two-tone heading rule:* if a heading dims its second half, end the first half cleanly as a complete clause.

**Guard Against Over-Correction:**
- Cutting em dashes -> avoid comma splices or robotic choppiness (vary sentence length).
- Cutting `"not X, but Y"` -> avoid smuggling `"rather than / instead of / without the"` everywhere (state the positive fact directly).
- Cutting hype words -> avoid sliding into calm virtue words (*"quietly thoughtful"*).
- Cutting rules of three -> avoid forcing everything into rigid pairs (use the natural count).

### 4. Final Copy Audit Pass (4 Checks in Isolation)
Strip layout and read every visible string on the screen:
1. **Rival-swap check:** paste a competitor's name into headlines and section headers — if the line still holds true, rewrite it from real product facts.
2. **Deletion check:** cut every word that neither clarifies state nor helps the user act.
3. **Read-aloud check:** catch remaining AI-tell clusters or over-corrected robotic cadence before shipping.
4. **Second-read check:** read each line once at speaking pace — if you had to re-read to parse it, name who acts, what they do, and what happens.
