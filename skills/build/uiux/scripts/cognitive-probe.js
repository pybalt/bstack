// Cognitive-load probe (zero dependencies).
// Inject into a live page, or run through `scripts/audit.mjs`, and call:
//   window.__cognitiveProbe({ draw: false, scope: "<css selector>" })
//
// It reports facts about the rendered page so mechanical checks cost nothing:
// - Measurable minimums: text contrast (APCA) and size, hit areas, input and
//   container boundaries, reading measure, horizontal overflow.
// - Structure: page outline, height in screens, figures stated more than once,
//   loud surfaces and filled buttons in the first screenful.
// It is a bubble level, not a judge: a motivated design choice outranks a note.

window.__cognitiveProbe = function (opts = {}) {
  const draw = opts.draw === true;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const isTouch = window.matchMedia("(pointer: coarse)").matches;
  const startScroll = { x: window.scrollX, y: window.scrollY };
  const root = (opts.scope && document.querySelector(opts.scope)) || document.body;

  document.querySelectorAll("[data-cog-overlay]").forEach((n) => n.remove());

  // --- Colour: any CSS colour (rgb, oklch, color-mix…) resolved through a canvas ---
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 1;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const colorCache = new Map();
  let unreadColors = 0;
  const parseColor = (str) => {
    if (!str || str === "transparent") return { r: 0, g: 0, b: 0, a: 0 };
    if (colorCache.has(str)) return colorCache.get(str);
    let out = null;
    const m = str.match(/^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:[\s,/]+([\d.]+%?))?\s*\)$/i);
    if (m) {
      const a = m[4] === undefined ? 1 : m[4].endsWith("%") ? parseFloat(m[4]) / 100 : +m[4];
      out = { r: +m[1], g: +m[2], b: +m[3], a };
    } else if (ctx) {
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = "#000";
      ctx.fillStyle = str;
      ctx.fillRect(0, 0, 1, 1);
      const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
      out = a === 0 ? { r: 0, g: 0, b: 0, a: 0 } : { r: (r * 255) / a, g: (g * 255) / a, b: (b * 255) / a, a: a / 255 };
    }
    if (!out) unreadColors++;
    colorCache.set(str, out);
    return out;
  };
  const hex = ({ r, g, b }) => "#" + [r, g, b].map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");

  const composite = (fg, bg) => ({
    r: fg.r * fg.a + bg.r * (1 - fg.a),
    g: fg.g * fg.a + bg.g * (1 - fg.a),
    b: fg.b * fg.a + bg.b * (1 - fg.a),
    a: 1,
  });

  const effectiveBg = (el) => {
    const layers = [];
    for (let cur = el; cur && cur.nodeType === 1; cur = cur.parentElement) {
      const c = parseColor(getComputedStyle(cur).backgroundColor);
      if (c && c.a > 0) {
        layers.push(c);
        if (c.a >= 0.999) break;
      }
    }
    let acc = { r: 255, g: 255, b: 255, a: 1 };
    for (let i = layers.length - 1; i >= 0; i--) acc = composite(layers[i], acc);
    return acc;
  };

  // APCA-W3 (0.0.98G-4g). Signed Lc: positive = dark text on light, negative = light on dark.
  const srgbToY = ({ r, g, b }) => {
    const lin = (v) => Math.pow(v / 255, 2.4);
    let y = 0.2126729 * lin(r) + 0.7151522 * lin(g) + 0.072175 * lin(b);
    if (y < 0.022) y += Math.pow(0.022 - y, 1.414);
    return y;
  };
  const apcaLc = (fg, bg) => {
    const f = fg.a < 1 ? composite(fg, bg) : fg;
    const Ytxt = srgbToY(f);
    const Ybg = srgbToY(bg);
    if (Math.abs(Ybg - Ytxt) < 0.0005) return 0;
    if (Ybg > Ytxt) {
      const s = (Math.pow(Ybg, 0.56) - Math.pow(Ytxt, 0.57)) * 1.14;
      return s < 0.1 ? 0 : +((s - 0.027) * 100).toFixed(1);
    }
    const s = (Math.pow(Ybg, 0.65) - Math.pow(Ytxt, 0.62)) * 1.14;
    return s > -0.1 ? 0 : +((s + 0.027) * 100).toFixed(1);
  };
  // CIE L* difference, for dark surface steps where APCA clips to zero.
  const lstar = ({ r, g, b }) => {
    const lin = (v) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : Math.pow((v / 255 + 0.055) / 1.055, 2.4));
    const Y = 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    return Y > 0.008856 ? 116 * Math.cbrt(Y) - 16 : 903.3 * Y;
  };
  const boundaryContrast = (fg, bg) => {
    const f = fg.a < 1 ? composite(fg, bg) : fg;
    return { lc: Math.abs(apcaLc(f, bg)), dL: +Math.abs(lstar(f) - lstar(bg)).toFixed(1) };
  };
  const chroma = ({ r, g, b }) => Math.max(r, g, b) - Math.min(r, g, b);

  // --- Visibility: what a reader can actually see (closed <details>, hidden, zero-size are out) ---
  const shown = (el) => {
    if (!el || el.nodeType !== 1) return false;
    if (el.closest('[aria-hidden="true"], .sr-only, [data-cog-overlay]')) return false;
    if (typeof el.checkVisibility === "function") {
      if (!el.checkVisibility({ opacityProperty: true, visibilityProperty: true, checkOpacity: true, checkVisibilityCSS: true })) return false;
    } else {
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) <= 0.01) return false;
    }
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  };

  const describe = (el) => {
    const label = (el.getAttribute("aria-label") || el.getAttribute("placeholder") || el.textContent || "")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 36);
    return `${el.tagName.toLowerCase()}${label ? ` "${label}"` : ""}`;
  };
  // A short CSS path, so a finding can be located again in the page.
  const selectorOf = (el) => {
    const parts = [];
    for (let cur = el; cur && cur.nodeType === 1 && cur !== document.body && parts.length < 4; cur = cur.parentElement) {
      if (cur.id) {
        parts.unshift(`#${CSS.escape(cur.id)}`);
        break;
      }
      const same = cur.parentElement ? [...cur.parentElement.children].filter((c) => c.tagName === cur.tagName) : [];
      const nth = same.length > 1 ? `:nth-of-type(${same.indexOf(cur) + 1})` : "";
      parts.unshift(cur.tagName.toLowerCase() + nth);
    }
    return parts.join(" > ");
  };

  const hasVisibleBorder = (cs) =>
    ["Top", "Right", "Bottom", "Left"].some((s) => {
      const c = parseColor(cs[`border${s}Color`]);
      return parseFloat(cs[`border${s}Width`]) >= 0.5 && c && c.a > 0.01;
    });
  const parentBgOf = (el) => (el.parentElement ? effectiveBg(el.parentElement) : { r: 255, g: 255, b: 255, a: 1 });

  // --- Findings: "below-minimum" breaks a measurable minimum; "note" is worth a look ---
  const findings = [];
  const overlayTargets = [];
  const push = (severity, check, message, el, extra = {}) => {
    findings.push({ severity, check, element: el ? describe(el) : "page", selector: el ? selectorOf(el) : null, message, ...extra });
    if (el) overlayTargets.push({ el, severity, tag: extra.tag || check });
  };
  const below = (check, message, el, extra) => push("below-minimum", check, message, el, extra);
  const note = (check, message, el, extra) => push("note", check, message, el, extra);

  // --- 1. Horizontal overflow ---
  const overflowPx = Math.round(document.documentElement.scrollWidth - vw);
  if (overflowPx > 2) below("overflow", `Horizontal overflow of ${overflowPx}px at ${vw}px width.`, null, { overflowPx });

  // --- 2. Text: contrast, size, reading measure ---
  const sizes = { headings: [], body: [] };
  const contrastPairs = new Map();
  const seenText = new Set();
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const txt = node.textContent.trim();
    const el = node.parentElement;
    if (txt.length < 2 || !el || seenText.has(el) || !shown(el)) continue;
    seenText.add(el);

    const cs = getComputedStyle(el);
    const fs = parseFloat(cs.fontSize);
    const fw = parseInt(cs.fontWeight, 10) || 400;
    const fg = parseColor(cs.color);
    if (!fg) continue;
    const bg = effectiveBg(el);
    const absLc = Math.abs(apcaLc(fg, bg));
    const isHeading = /^H[1-6]$/.test(el.tagName) || el.getAttribute("role") === "heading";
    if (isHeading) sizes.headings.push(fs);
    else if (txt.length >= 25) sizes.body.push(fs);

    if (fs < 12) below("small-text", `Text at ${fs.toFixed(1)}px (minimum 12px).`, el, { fontSize: fs, tag: `${fs.toFixed(0)}px` });

    // Minimums from SKILL.md: Lc 45 for large headings (24px bold or 36px), 75 for
    // running text and anything under 14px, 60 for other labels and headings.
    const isLarge = (fs >= 24 && fw >= 600) || fs >= 36;
    const isLabel = isHeading || txt.length < 40 || Boolean(el.closest("nav, header, button, a, label"));
    const minLc = isLarge ? 45 : fs < 14 ? 75 : isLabel ? 60 : 75;
    if (absLc < minLc && txt.length >= 3) {
      const pair = `${hex(composite(fg, bg))} on ${hex(bg)}`;
      const key = `${pair} · ${Math.round(fs)}px`;
      if (!contrastPairs.has(key)) contrastPairs.set(key, { pair, fontSize: Math.round(fs), lc: absLc, minLc, count: 0, examples: [] });
      const group = contrastPairs.get(key);
      group.count++;
      if (group.examples.length < 3) group.examples.push(txt.slice(0, 40));
      below("low-contrast", `Contrast |Lc| ${absLc} (minimum ${minLc} at ${fs.toFixed(0)}px/${fw}), ${pair}.`, el, { lc: absLc, minLc, pair, fontSize: fs, tag: `Lc ${absLc}` });
    }

    if (txt.length >= 90 && /^(P|DIV|LI|BLOCKQUOTE|DD)$/.test(el.tagName)) {
      const approxCh = Math.round(el.getBoundingClientRect().width / (fs * 0.52));
      if (approxCh > 82) note("long-measure", `Prose line of about ${approxCh} characters (comfortable range 45–75).`, el, { approxCh, tag: `~${approxCh}ch` });
    }
  }
  const maxHeading = sizes.headings.length ? Math.max(...sizes.headings) : null;
  const medianBody = sizes.body.length ? sizes.body.sort((a, b) => a - b)[Math.floor(sizes.body.length / 2)] : 14;

  // --- 3. Containers: faint boundaries, nesting depth ---
  let maxCardDepth = 0;
  const hasVisibleSurface = (el, cs) => {
    const bg = parseColor(cs.backgroundColor);
    const fill = bg && bg.a > 0.02 ? boundaryContrast(bg, parentBgOf(el)) : { lc: 0, dL: 0 };
    return fill.dL >= 3.5 || fill.lc >= 6 || hasVisibleBorder(cs) || (cs.boxShadow && cs.boxShadow !== "none");
  };
  let faintBoundaries = 0;
  root.querySelectorAll("section, article, aside, div, form, fieldset").forEach((el) => {
    if (!shown(el)) return;
    const r = el.getBoundingClientRect();
    if (r.width < 80 || r.height < 36) return;
    const cs = getComputedStyle(el);

    if (hasVisibleBorder(cs) && r.width > 160 && r.height > 60) {
      const parentBg = parentBgOf(el);
      const ownBg = parseColor(cs.backgroundColor);
      const fill = ownBg && ownBg.a > 0.02 ? boundaryContrast(ownBg, parentBg) : { lc: 0, dL: 0 };
      const bColor = parseColor(cs.borderTopColor) || parseColor(cs.borderLeftColor);
      const border = bColor ? boundaryContrast(bColor, parentBg) : { lc: 0, dL: 0 };
      if (border.lc < 15 && border.dL < 12 && fill.dL < 4 && ++faintBoundaries <= 6) {
        note("faint-boundary", `Container edge barely separates from its background (border Lc ${border.lc}, dL ${border.dL}; fill dL ${fill.dL}).`, el, { tag: "faint edge" });
      }
    }

    if (hasVisibleSurface(el, cs) && r.width < vw * 0.96) {
      let depth = 1;
      for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
        if (p.getBoundingClientRect().width < vw * 0.96 && hasVisibleSurface(p, getComputedStyle(p))) depth++;
      }
      if (depth > maxCardDepth) maxCardDepth = depth;
    }
  });
  if (maxCardDepth >= 3) note("nested-surfaces", `Bordered or filled surfaces nest ${maxCardDepth} deep.`, null, { maxCardDepth });

  // --- 4. Controls: hit areas, labels, input boundaries ---
  // Effective hit area: the box plus however far beyond it the control still receives
  // the pointer (a padded wrapper, a pseudo-element extension, a label).
  const hitArea = (el) => {
    el.scrollIntoView({ block: "center", inline: "nearest", behavior: "instant" });
    const r = el.getBoundingClientRect();
    const cx = r.left + r.width / 2;
    const cy = r.top + r.height / 2;
    const label = el.closest("label");
    const owns = (x, y) => {
      if (x < 0 || y < 0 || x >= vw || y >= vh) return false;
      const hit = document.elementFromPoint(x, y);
      return Boolean(hit) && (hit === el || el.contains(hit) || (label !== null && label.contains(hit)));
    };
    if (!owns(cx, cy)) return null;
    const reach = (dx, dy, from) => {
      let d = 0;
      while (d < 30 && owns(cx + dx * (from + d + 1), cy + dy * (from + d + 1))) d++;
      return d;
    };
    return {
      width: Math.round(r.width + reach(-1, 0, r.width / 2) + reach(1, 0, r.width / 2)),
      height: Math.round(r.height + reach(0, -1, r.height / 2) + reach(0, 1, r.height / 2)),
    };
  };

  const minTarget = isTouch ? 44 : 24;
  const filledButtons = [];
  const interactives = [...root.querySelectorAll('a[href], button, input:not([type="hidden"]), select, textarea, [role="button"], [tabindex="0"]')].filter(shown);
  interactives.forEach((el) => {
    const cs = getComputedStyle(el);
    const r = el.getBoundingClientRect();
    if (r.width < minTarget || r.height < minTarget) {
      const hit = hitArea(el) || { width: Math.round(r.width), height: Math.round(r.height) };
      if (hit.width < minTarget || hit.height < minTarget) {
        (isTouch ? below : note)("small-target", `Hit area ${hit.width}x${hit.height}px (minimum ${minTarget}px for ${isTouch ? "touch" : "pointer"}).`, el, { tag: `${Math.min(hit.width, hit.height)}px target` });
      }
    }

    if (/^(INPUT|SELECT|TEXTAREA)$/.test(el.tagName)) {
      const id = el.getAttribute("id");
      const labelled = (id && document.querySelector(`label[for="${CSS.escape(id)}"]`)) || el.closest("label") || el.getAttribute("aria-label") || el.getAttribute("aria-labelledby");
      if (!labelled) below("unlabelled-control", "Form control without a bound label or accessible name.", el, { tag: "no label" });
      if (isTouch && parseFloat(cs.fontSize) < 16) below("small-text", `Touch input at ${cs.fontSize} (under 16px, iOS zooms the page).`, el, { tag: "input <16px" });
      const parentBg = parentBgOf(el);
      const ownBg = parseColor(cs.backgroundColor);
      const bColor = parseColor(cs.borderBottomColor) || parseColor(cs.borderTopColor);
      const fill = ownBg && ownBg.a > 0.02 ? boundaryContrast(ownBg, parentBg) : { lc: 0, dL: 0 };
      const border = bColor && hasVisibleBorder(cs) ? boundaryContrast(bColor, parentBg) : { lc: 0, dL: 0 };
      if (Math.max(fill.lc, border.lc) < 15 && Math.max(fill.dL, border.dL) < 12) {
        below("faint-input", `Input blends into its background (fill dL ${fill.dL}, border Lc ${border.lc}).`, el, { tag: "faint input" });
      }
    }

    if ((el.tagName === "DIV" || el.tagName === "SPAN") && el.getAttribute("role") === "button") {
      note("non-native-control", `<${el.tagName.toLowerCase()} role="button"> in place of a native button.`, el, { tag: "div button" });
    }
  });
  window.scrollTo(startScroll.x, startScroll.y);

  // --- 5. First screenful: what competes for the first glance ---
  const inFirstScreen = (r) => r.top >= 0 && r.top < vh && r.bottom > 0;
  interactives.forEach((el) => {
    const r = el.getBoundingClientRect();
    if (!/^(BUTTON|A)$/.test(el.tagName) || !inFirstScreen(r) || r.width < 72 || r.height < 30) return;
    const bg = parseColor(getComputedStyle(el).backgroundColor);
    if (!bg || bg.a <= 0.5) return;
    const pop = boundaryContrast(bg, parentBgOf(el));
    if (pop.lc >= 30 || pop.dL >= 28 || chroma(bg) - chroma(parentBgOf(el)) >= 65) filledButtons.push(describe(el));
  });
  // Loud surfaces: sizeable areas with a saturated fill or a pattern, counted once per nest.
  const loudSurfaces = [];
  root.querySelectorAll("section, article, aside, div, a, button, li").forEach((el) => {
    if (!shown(el)) return;
    const r = el.getBoundingClientRect();
    if (!inFirstScreen(r) || r.width * r.height < vw * vh * 0.012) return;
    const cs = getComputedStyle(el);
    const bg = parseColor(cs.backgroundColor);
    const saturated = bg && bg.a > 0.3 && chroma(bg) >= 28;
    const patterned = cs.backgroundImage && cs.backgroundImage !== "none";
    if (!(saturated || patterned)) return;
    if (loudSurfaces.some((s) => s.el.contains(el))) return;
    loudSurfaces.push({ el, text: describe(el) });
  });

  // --- 6. Structure: outline, height in screens, figures stated more than once ---
  const docHeight = Math.max(document.documentElement.scrollHeight, document.body.scrollHeight);
  const screenOf = (el) => +((el.getBoundingClientRect().top + window.scrollY) / vh + 1).toFixed(1);
  const outline = [...root.querySelectorAll('h1, h2, h3, [role="heading"]')]
    .filter(shown)
    .slice(0, 40)
    .map((h) => ({
      level: /^H[1-6]$/.test(h.tagName) ? +h.tagName[1] : +(h.getAttribute("aria-level") || 2),
      text: h.textContent.replace(/\s+/g, " ").trim().slice(0, 60),
      screen: screenOf(h),
    }));

  // A figure counts with 3+ digits, or 2+ digits and a currency sign. Percentages,
  // small counts and bare years repeat by nature and say nothing about structure.
  const figureRe = /(\d{1,3}(?:[.,  ]\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)(\s?[%€$£])?/g;
  const figures = new Map();
  const figureWalker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let node = figureWalker.nextNode(); node; node = figureWalker.nextNode()) {
    const host = node.parentElement;
    if (!host || !shown(host) || host.closest("script, style, time")) continue;
    const text = node.textContent;
    const nextText = host.nextElementSibling?.textContent || "";
    for (const m of text.matchAll(figureRe)) {
      const value = m[1].replace(/[  ]/g, ".");
      const digits = value.replace(/\D/g, "").length;
      const unit = (m[2] || nextText.match(/^\s*[%€$£]/)?.[0] || "").trim();
      if (/^(19|20)\d{2}$/.test(value) || unit === "%" || digits < (unit ? 2 : 3)) continue;
      if (!figures.has(value)) figures.set(value, []);
      const seen = figures.get(value);
      if (seen.some((s) => s.el === host)) continue;
      seen.push({ el: host, screen: screenOf(host), context: text.replace(/\s+/g, " ").trim().slice(0, 48) });
    }
  }
  const repeated = [...figures.entries()]
    .filter(([, seen]) => seen.length >= 2)
    .sort((a, b) => b[1].length - a[1].length)
    .slice(0, 15)
    .map(([value, seen]) => ({ value, times: seen.length, where: seen.slice(0, 8).map((s) => ({ screen: s.screen, context: s.context })) }));

  if (vw <= 520 && !isTouch) {
    note("touch-not-emulated", "Phone width without touch emulation: targets and styles meant for touch were not measured. Emulate touch (pointer: coarse) for a true reading.", null);
  }
  if (unreadColors > 0) note("unread-colours", `${unreadColors} colour value(s) could not be read; contrast for those elements was skipped.`, null);

  // --- Overlay for screenshots: boxes in page coordinates, so they survive a full-page capture ---
  if (draw) {
    const byEl = new Map();
    for (const item of overlayTargets) {
      if (!byEl.has(item.el)) byEl.set(item.el, { severity: item.severity, tags: [] });
      const entry = byEl.get(item.el);
      if (item.severity === "below-minimum") entry.severity = "below-minimum";
      if (!entry.tags.includes(item.tag)) entry.tags.push(item.tag);
    }
    let drawn = 0;
    for (const [el, info] of byEl.entries()) {
      if (drawn++ >= 60) break;
      const r = el.getBoundingClientRect();
      const color = info.severity === "below-minimum" ? "#ff4d4f" : "#f5a623";
      const box = document.createElement("div");
      box.dataset.cogOverlay = "";
      Object.assign(box.style, {
        position: "absolute",
        left: `${r.left + window.scrollX}px`,
        top: `${r.top + window.scrollY}px`,
        width: `${r.width}px`,
        height: `${r.height}px`,
        border: `2px dashed ${color}`,
        zIndex: "2147483645",
        pointerEvents: "none",
      });
      document.documentElement.appendChild(box);
      const tag = document.createElement("div");
      tag.dataset.cogOverlay = "";
      Object.assign(tag.style, {
        position: "absolute",
        left: `${Math.min(Math.max(4, r.left), vw - 180)}px`,
        top: `${Math.max(4, r.top + window.scrollY - 18)}px`,
        padding: "1px 6px",
        borderRadius: "4px",
        background: color,
        color: "#0a0a0d",
        font: "700 10px/1.4 ui-monospace, SFMono-Regular, monospace",
        whiteSpace: "nowrap",
        zIndex: "2147483646",
        pointerEvents: "none",
      });
      tag.textContent = info.tags.slice(0, 2).join(" + ");
      document.documentElement.appendChild(tag);
    }
  }

  const count = (severity) => findings.filter((f) => f.severity === severity).length;
  return {
    viewport: { width: vw, height: vh, isTouch },
    scope: opts.scope && root !== document.body ? opts.scope : null,
    summary: {
      belowMinimum: count("below-minimum"),
      notes: count("note"),
      overflowPx,
      maxCardDepth,
      headingToBodyRatio: maxHeading ? +(maxHeading / medianBody).toFixed(2) : null,
      screens: +(docHeight / vh).toFixed(1),
      repeatedFigures: repeated.length,
    },
    // Low contrast grouped by colour pair: a global token shows up as one line, not hundreds.
    contrastPairs: [...contrastPairs.values()].sort((a, b) => b.count - a.count),
    firstScreen: { filledButtons, loudSurfaces: loudSurfaces.map((s) => s.text) },
    structure: { screens: +(docHeight / vh).toFixed(1), outline, repeated },
    findings,
  };
};
