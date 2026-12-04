# Dashboards, Charts & Data Tables (Knaflic / Tufte / Cleveland & McGill)

Load this reference when building or auditing analytics dashboards, KPI strips, data tables, or `visual-brief` charts.

## 1. Context First: Monitor vs. Explore vs. Explain

Before picking any chart or grid, answer: **who** is looking, **what decision** they need to make, and **what action** follows.
- **Dashboards exist for exception-spotting:** place the primary status, exception, or decision summary top-left (*Golden Zone*); move supporting slices below or on demand. Avoid equal-weight KPI walls where everything shouts equally.
- **Match internal health with user outcomes:** pair system proxies (`99.9% uptime`) with real user outcomes (`p95 latency`, task pass rate) so a dashboard never reads green while users degrade.

## 2. Perceptual Encoding Hierarchy (Cleveland & McGill)

Assign the main numeric comparison to the highest-accuracy visual channel available:
1. **Position on a common aligned scale** *(highest accuracy)* — bar charts, dot/dumbbell slopes, scatterplots, aligned small multiples.
2. **Length / direction** — baseline-aligned bars, line trajectories.
3. **Angle / slope** — two-point slopegraphs (weak for pie slices).
4. **Area / volume** — treemaps, proportional bubbles (scale by **area**, never radius).
5. **Color lightness / saturation** — sequential or diverging heatmaps (never rainbow ramps).
6. **Color hue** — nominal grouping only (`<= 5–6` hues, always paired with direct labels, line style, or pattern).

## 3. Chart & Table Selection Rules

- **Headline hero number (when 1–2 metrics suffice):** Plain large `tabular-nums` figure anchored with baseline, period, and target/delta — never a decorative speedometer gauge.
- **Bullet chart:** Actual bar + vertical target tick + qualitative bands (`poor / ok / good`).
- **Bar charts:** Sort by value unless the axis has natural order (time, funnel steps). **Always start bars at zero**; prefer horizontal bars for long labels instead of rotated text. Cap stacked bars at `<= 3–4` segments.
- **Line charts:** Wider-than-tall (`2:1` to `3:1`); non-zero Y-axis is valid when small changes matter, provided bounds are clearly labeled.
- **Tables (Knaflic + Seow):** Left-align text, right-align numbers with `tabular-nums`, replace heavy grid boxes/zebra stripes with whitespace + hairline row rules, and sort by the primary metric. Dense, searchable **expert tables** are exempt from the `4 ± 1` chunk cap; layer **sequential/diverging heatmap tinting** inside cells for rapid anomaly scanning.
- **Avoid:** 3D charts, pies/donuts with `> 4` slices or near-equal shares, and dual Y-axes.

## 4. Declutter & Direct Attention (*Gray + 1 Accent*)

Humans detect isolated pre-attentive cues in `< 250ms`:
- **Default context to calm neutrals:** push historical baselines, benchmark controls, gridlines, and secondary series into muted gray (`--ctl` / `--muted`) and remove outer bounding boxes.
- **Spend ONE deliberate accent color** on the winning series, active slice, or threshold breach — matching label color to mark color (*Similarity*).
- **Direct labels over detached legends:** label series directly beside their line/bar ends whenever `<= 4` series don't collide, eliminating eye ping-pong (*Split-Attention Effect*). Keep tooltips strictly for supplemental drill-down; every chart must remain readable as a static screenshot.
- **Integrity & Copy:** State the conclusion or decision question in the title (with active filter/date scope beneath); pair relative `%` deltas with absolute figures (`+18% · $42k -> $49.6k`); disclose small `n=` or missing ranges visibly; keep bars at zero baseline; never use red/green alone without text/symbol/dashed-line encoding (~8% red-green CVD).
