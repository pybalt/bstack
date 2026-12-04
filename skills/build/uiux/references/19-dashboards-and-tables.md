# Dashboards, Charts & Data Tables (Knaflic / Tufte / Cleveland & McGill)

Load this reference when designing, redesigning, or auditing analytics dashboards, KPI views, charts, data tables, or `visual-brief` visualizations. Grounded in **Cole Nussbaumer Knaflic (*Storytelling with Data*)**, **Cleveland & McGill (perceptual encoding)**, and **Edward Tufte (data-ink ratio)**.

---

## 1. Context First: Exploratory vs. Explanatory (Knaflic)

Before picking a chart or laying out a grid, answer three questions: **who** is looking, **what decision** they need to make, and **what action** follows.

- **Exploratory analysis** is how an analyst searches a dataset for patterns. **Explanatory communication** is what belongs on screen so a decision-maker grasps the signal in seconds.
- **Dashboards exist for monitoring and exception-spotting:** show current status, surface what is off-track, and let readers drill down on demand. Never ship equal-weight walls of charts where every KPI shouts at the exact same visual volume.
- **Golden Zone & Z-reading:** without stronger cues, eyes enter top-left and scan in a Z path. Place the primary status, exception, or decision takeaway top-left; move supporting breakdowns below or behind drill-downs.
- **Match cadence and pair proxy + user outcome:** align refresh cadence to the decision horizon (strategic = monthly/quarterly, tactical = weekly/monthly, operational = daily/real-time). Always pair internal system proxies (`99.9% uptime`) with real user outcomes (`p95 latency`, task completion rate) so a dashboard never reads green while users degrade.

---

## 2. Perceptual Encoding Hierarchy (Cleveland & McGill)

Assign the primary numeric comparison to the highest-accuracy visual channel available:

| Rank | Visual Channel | Best Chart Types | Precision Notes |
| :---: | :--- | :--- | :--- |
| **1** | **Position on a common aligned scale** | Bar charts, dot plots, scatterplots, aligned small multiples | Highest human decoding accuracy |
| **2** | **Length / direction** | Baseline-aligned bars, line trajectories | Only the baseline series in a stacked bar shares an aligned zero |
| **3** | **Angle / slope** | Two-point slopegraphs, trend slopes | Weak for comparing pie slice angles |
| **4** | **Area / volume** | Treemaps, proportional bubbles | Approximate magnitudes only — **scale by area, never radius** |
| **5** | **Color lightness / saturation** | Sequential or diverging heatmaps | Never use rainbow / jet color ramps (false perceptual bands) |
| **6** | **Color hue** | Nominal grouping (`<= 5–6` hues) | Always pair with direct labels, line style, pattern, or shape |

---

## 3. Choose the Right Display (and Know When Not to Chart)

| Task / Comparison | Best Display | Hard Rules & Guardrails |
| :--- | :--- | :--- |
| **1–2 headline metrics** | **Simple Hero Number** | Large `tabular-nums` figure anchored with baseline, period, and target/delta — **never** wrap a lone figure in a speedometer/arc gauge. |
| **KPI vs target + bands** | **Bullet Chart** *(Stephen Few)* | Actual bar + crisp vertical target tick + qualitative bands (`poor / ok / good`). Replaces decorative gauges cleanly. |
| **Exact lookup / mixed units** | **Clean Data Table** | Strip heavy cell boxes & harsh zebra stripes; use whitespace + whisper-subtle horizontal hairlines. **Left-align text, right-align numbers** (or decimal-align) with `tabular-nums`; avoid center-aligned body columns. Default sort by primary metric. Use `—` for missing/null (never `0`). |
| **Exact figures + pattern spotting** | **Table with Embedded Heatmap** | Layer single-hue sequential (`0 -> max`) or two-hue diverging (neutral midpoint at `0` / target) cell tints so highs, lows, and outliers pop pre-attentively. |
| **Dense repeat-user workflows** | **Expert Table (Seow Exemption)** | Dense, ordered, searchable tables for repeat operators are exempt from the `4 ± 1` chunk limit. Strip chrome instead of slicing into tiny pages; **virtualize DOM** past `~100–200` visible rows and keep headers sticky. |
| **Categorical comparison** | **Bar Chart** *(vertical or horizontal)* | **Always start bars at a zero baseline** (eyes compare bar length proportionally). Sort by value unless axis has natural order (time, funnel, age bands). Use horizontal bars for long labels instead of rotating text `90°`. Cap stacked bars at `<= 3–4` segments; use small multiples for middle-segment comparisons. |
| **Continuous time trend** | **Line Chart** | Wider-than-tall aspect ratio (`2:1` to `3:1`) so slopes aren't distorted. Non-zero Y-axis is valid *only* on line charts when tight ranges matter (`2.1%–2.8%`), provided bounds are visibly labeled. |
| **Two-period shift** | **Slopegraph / Dumbbell** | Crisp Before -> After delta across `<= 8–10` categories; color-code improvement vs regression with paired direction/sign. |
| **Variance / distribution** | **Boxplot / Histogram / Scatter / Bell** | Show distribution shape (`median`, `IQR`, outliers, `p95/p99`) whenever averages hide heavy tails or skew. |
| **Many series (`> 4–5`)** | **Small Multiples** | Shared axes and scales across compact panels instead of tangled spaghetti charts. |
| **Avoid by default** | *3D charts, > 4-slice pies/donuts, dual Y-axes* | 3D perspective distorts magnitude; pies fail on close shares; dual Y-axes invite false correlation via arbitrary scale ratios. |

---

## 4. Declutter with Gestalt (Knaflic + Tufte)

Clutter is every pixel that consumes space without carrying signal:

1. **Strip non-data ink:** remove outer chart boxes, heavy gridlines, redundant tick marks, and dot markers on smooth dense lines. Label selectively (start/end points, peaks, threshold breaches) instead of stamping numbers on every single point.
2. **Direct labels over detached legends:** place series names (and final values) right beside their line end or bar whenever `<= 4` series don't collide — eliminates eye ping-pong (*Split-Attention Effect*).
3. **Proximity before containers:** group related KPIs and charts through alignment and whitespace before adding wrapper cards (`cog/carditis`).
4. **Static-screenshot readability:** tooltips belong strictly to supplemental drill-down — every chart and KPI card must remain fully understandable in a frozen screenshot or print view.
5. **Responsive interaction & cardinality hygiene:** **disable chart entry animations on cross-filter updates** so slicing feels immediate (`0ms` re-entry). Cap visual cardinality: group long tails into `"Other"`, move `> ~40–50` categories into a searchable table, and downsample dense line series.

---

## 5. Direct Attention Pre-Attentively ("Gray + 1 Accent")

Humans process isolated pre-attentive cues in `< 250 ms` before conscious reading:

- **Default context to calm neutral gray:** push comparison series, historical baselines, axes, gridlines, and secondary rows back into low-contrast neutrality (keeping readable labels at `>= Lc 60`).
- **Spend ONE deliberate accent color** exclusively on the winning series, active slice, or threshold breach demanding action. Never stack competing pre-attentive cues (accent hue + heavy box + oversized weight) across unrelated items on the same chart.
- **Match label color to mark color** on the highlighted series so grouping occurs instantaneously (*Similarity*).
- **Color-vision safety (CVD) & alert restraint:** ~8% of men have red-green color-vision deficiency — prefer blue/orange defaults and vary line styles (`solid`, `dashed`, `dotted`) or markers alongside hue. Reserve red strictly for genuine threshold breaches (ideally evaluated against a rolling or seasonality-adjusted baseline rather than stale static limits that breed alert fatigue).

---

## 6. Four-Criteria Visualization Audit

Audit every dashboard view, chart, and `visual-brief` artifact against all four lenses (subordinate to the owner's brief and product tokens):

| Criterion | What to Verify |
| :--- | :--- |
| **1. Clarity** | Title states the **takeaway or exact decision question** (*"Churn rose 34% after onboarding step 3"*, not *"Q3 Churn Chart"*), paired with a quiet scope subtitle listing active filters, date window, and `"Data as of [timestamp]"` so exported screenshots retain context. Include an inline formula cue (`"How is this calculated?"`) whenever metric definitions can be disputed. |
| **2. Efficiency** | High data-ink ratio; neutral context with 1 focal accent; direct labels; zero decorative gradients, textures, or equal-weight KPI grids hiding priority. |
| **3. Integrity** | Zero baseline on all bars; uniform axis intervals; full, non-cherry-picked date windows; **relative `%` paired with absolutes** (`+18% · $42k -> $49.6k`); missing, estimated, or small-sample ranges (`n=`, confidence bands) disclosed visibly rather than silently plotted as zero. |
| **4. Emotional Calibration & A11y** | Calm baseline tone, restrained alert colors, non-color redundancy (symbols/patterns/dashed strokes), APCA legibility (`>= Lc 75` for small chart labels), and readable static layout across `390px` and `1440px` without hover dependency. |
