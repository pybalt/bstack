#!/usr/bin/env node
// Runs `cognitive-probe.js` on a page at several widths through local Chrome/Edge (CDP, zero dependencies).
//
//   node audit_cdp.mjs <url-or-html-file> [--widths 390,1440] [--screenshots <dir>] [--json]
//                  [--scope "<css selector>"] [--theme light|dark] [--timeout <seconds>]
//                  [--cookie name=value]... [--local-storage key=value]... [--storage-state <file.json>]
//
// Pages behind a login: pass the session with --cookie (repeatable) or with a
// Playwright storage state file (--storage-state), saved after signing in.
// Phone widths (<= 520) run with touch emulation, so `(pointer: coarse)` styles apply.
// Requires Node 22+ (native WebSocket) and Chrome/Edge/Chromium installed locally.

import fs from "node:fs";
import path from "node:path";
import os from "node:os";
import { spawn } from "node:child_process";
import { pathToFileURL, fileURLToPath } from "node:url";

const args = process.argv.slice(2);
const valueFlags = new Set(["--widths", "--screenshots", "--scope", "--cookie", "--storage-state", "--theme", "--timeout", "--local-storage"]);
const flag = (name) => {
  const i = args.indexOf(name);
  return i !== -1 && args[i + 1] ? args[i + 1] : null;
};
const flagAll = (name) => args.flatMap((a, i) => (a === name && args[i + 1] ? [args[i + 1]] : []));
const targetArg = args.find((a, i) => !a.startsWith("--") && !valueFlags.has(args[i - 1]));
const help = `Usage: node audit_cdp.mjs <url-or-html-file> [options]

  --widths 390,1440        Widths to measure. Widths up to 520 run as a touch phone.
  --scope "<selector>"     Measure only inside this element: the piece you changed, not the app shell around it.
  --screenshots <dir>      Save the first screenful and the full page, clean (to judge the design) and
                           *-marked.png with findings outlined.
  --theme light|dark       Emulate prefers-color-scheme. For themes kept in localStorage, use --local-storage.
  --timeout <seconds>      How long to wait for each page load (default 60; a dev server's first compile is slow).
  --json                   Print the full report as JSON.
  --cookie name=value      Send a cookie with the page (repeatable): a session for pages behind a login.
  --local-storage key=value  Set a localStorage item on the page's origin before it loads (repeatable).
  --storage-state <file>   Use a saved browser session (Playwright storage state: cookies and localStorage).
  --help                   Show this help.`;
if (args.includes("--help") || args.includes("-h")) {
  console.log(help);
  process.exit(0);
}
if (!targetArg) {
  console.error(help);
  process.exit(1);
}

const jsonOnly = args.includes("--json");
const widths = (flag("--widths") || "390,1440").split(",").map((w) => parseInt(w, 10)).filter(Boolean);
const shotsDir = flag("--screenshots") ? path.resolve(flag("--screenshots")) : null;
if (shotsDir) fs.mkdirSync(shotsDir, { recursive: true });
const scope = flag("--scope");
const theme = flag("--theme");
if (theme && !["light", "dark"].includes(theme)) {
  console.error("--theme takes light or dark.");
  process.exit(1);
}
const loadTimeoutMs = (parseFloat(flag("--timeout")) || 60) * 1000;
const targetUrl = /^https?:|^file:/i.test(targetArg) ? targetArg : pathToFileURL(path.resolve(targetArg)).href;

// Session: cookies from --cookie and from a Playwright storage state; localStorage from the latter.
const cookies = flagAll("--cookie").map((pair) => {
  const eq = pair.indexOf("=");
  return { name: pair.slice(0, eq), value: pair.slice(eq + 1), url: targetUrl };
});
const localStorageByOrigin = {};
if (flag("--storage-state")) {
  const state = JSON.parse(fs.readFileSync(path.resolve(flag("--storage-state")), "utf8"));
  for (const c of state.cookies || []) {
    const cookie = { name: c.name, value: c.value, domain: c.domain, path: c.path || "/", secure: Boolean(c.secure), httpOnly: Boolean(c.httpOnly) };
    if (c.expires && c.expires > 0) cookie.expires = c.expires;
    if (["Strict", "Lax", "None"].includes(c.sameSite)) cookie.sameSite = c.sameSite;
    cookies.push(cookie);
  }
  for (const o of state.origins || []) localStorageByOrigin[o.origin] = o.localStorage || [];
}
const extraStorage = flagAll("--local-storage").map((pair) => {
  const eq = pair.indexOf("=");
  return { name: pair.slice(0, eq), value: pair.slice(eq + 1) };
});
if (extraStorage.length && /^https?:/i.test(targetUrl)) {
  const origin = new URL(targetUrl).origin;
  localStorageByOrigin[origin] = [...(localStorageByOrigin[origin] || []).filter((i) => !extraStorage.some((e) => e.name === i.name)), ...extraStorage];
}

const probeSource = fs.readFileSync(path.join(path.dirname(fileURLToPath(import.meta.url)), "cognitive-probe.js"), "utf8");

function findBrowser() {
  if (process.env.CHROMIUM_PATH && fs.existsSync(process.env.CHROMIUM_PATH)) return process.env.CHROMIUM_PATH;
  const candidates =
    process.platform === "win32"
      ? [
          `${process.env.ProgramFiles}\\Google\\Chrome\\Application\\chrome.exe`,
          `${process.env["ProgramFiles(x86)"]}\\Google\\Chrome\\Application\\chrome.exe`,
          `${process.env.LOCALAPPDATA}\\Google\\Chrome\\Application\\chrome.exe`,
          `${process.env.ProgramFiles}\\Microsoft\\Edge\\Application\\msedge.exe`,
          `${process.env["ProgramFiles(x86)"]}\\Microsoft\\Edge\\Application\\msedge.exe`,
        ]
      : process.platform === "darwin"
        ? ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium"]
        : ["/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"];
  return candidates.find((p) => p && fs.existsSync(p)) || null;
}

const browserPath = findBrowser();
if (!browserPath) {
  console.error("No local Chrome/Edge/Chromium found. Set CHROMIUM_PATH, or inject cognitive-probe.js into your own browser session.");
  process.exit(2);
}

const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "cog-probe-"));
const port = 9300 + Math.floor(Math.random() * 500);
const child = spawn(
  browserPath,
  ["--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--no-default-browser-check", `--remote-debugging-port=${port}`, `--user-data-dir=${userDataDir}`, "about:blank"],
  { stdio: ["ignore", "pipe", "pipe"] }
);

async function waitForWsUrl(timeoutMs = 12000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`);
      if (res.ok) {
        const page = (await res.json()).find((t) => t.type === "page" && t.webSocketDebuggerUrl);
        if (page) return page.webSocketDebuggerUrl;
      }
    } catch {}
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error("Timed out waiting for Chrome CDP endpoint");
}

function connectCdp(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl);
    let seq = 0;
    const pending = new Map();
    const listeners = new Map();
    ws.addEventListener("open", () => {
      resolve({
        send(method, params = {}) {
          const id = ++seq;
          return new Promise((res, rej) => {
            pending.set(id, { res, rej });
            ws.send(JSON.stringify({ id, method, params }));
          });
        },
        once(event, timeoutMs = 10000) {
          return new Promise((res, rej) => {
            const t = setTimeout(() => rej(new Error(`Timeout waiting for ${event}`)), timeoutMs);
            listeners.set(event, (params) => {
              clearTimeout(t);
              res(params);
            });
          });
        },
        close() {
          ws.close();
        },
      });
    });
    ws.addEventListener("error", reject);
    ws.addEventListener("message", (ev) => {
      const msg = JSON.parse(String(ev.data));
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) rej(new Error(msg.error.message));
        else res(msg.result);
      } else if (msg.method && listeners.has(msg.method)) {
        const cb = listeners.get(msg.method);
        listeners.delete(msg.method);
        cb(msg.params);
      }
    });
  });
}

function printReport(r) {
  const s = r.summary;
  console.log(
    `\n[${r.viewport.width}x${r.viewport.height}${r.viewport.isTouch ? " touch" : ""}${r.scope ? ` scope ${r.scope}` : ""}] below minimum: ${s.belowMinimum} | notes: ${s.notes} | overflow: ${s.overflowPx}px | screens: ${s.screens} | heading/body: ${s.headingToBodyRatio ?? "n/a"}`
  );
  if (r.contrastPairs.length) {
    console.log("  Low contrast, by colour pair:");
    for (const g of r.contrastPairs.slice(0, 8)) {
      console.log(`    ${g.count}x  ${g.pair} at ${g.fontSize}px: Lc ${g.lc} (minimum ${g.minLc}), e.g. "${g.examples[0]}"`);
    }
  }
  const rest = r.findings.filter((f) => f.check !== "low-contrast");
  const byCheck = new Map();
  for (const f of rest) byCheck.set(f.check, [...(byCheck.get(f.check) || []), f]);
  for (const [check, list] of byCheck) {
    console.log(`  ${list[0].severity === "below-minimum" ? "Below minimum" : "Note"} Â· ${check} (${list.length}):`);
    for (const f of list.slice(0, 4)) console.log(`    ${f.element}: ${f.message}`);
    if (list.length > 4) console.log(`    â€¦ +${list.length - 4} more (--json for all)`);
  }
  const fsn = r.firstScreen;
  console.log(`  First screenful: ${fsn.filledButtons.length} filled button(s), ${fsn.loudSurfaces.length} loud surface(s).`);
  if (r.structure.outline.length) {
    console.log("  Outline: " + r.structure.outline.map((h) => `H${h.level} ${h.text} (screen ${h.screen})`).join(" | "));
  }
  if (r.structure.repeated.length) {
    console.log("  Stated more than once: " + r.structure.repeated.map((f) => `${f.value} x${f.times}`).join(", "));
  }
}

try {
  const cdp = await connectCdp(await waitForWsUrl());
  await cdp.send("Page.enable");
  await cdp.send("Runtime.enable");
  await cdp.send("Network.enable");
  if (cookies.length) await cdp.send("Network.setCookies", { cookies });
  if (Object.keys(localStorageByOrigin).length) {
    await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
      source: `(() => { const items = (${JSON.stringify(localStorageByOrigin)})[location.origin]; if (items) for (const { name, value } of items) { try { localStorage.setItem(name, value); } catch {} } })();`,
    });
  }

  if (theme) await cdp.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: theme }] });

  const reports = [];
  for (const width of widths) {
    const phone = width <= 520;
    await cdp.send("Emulation.setDeviceMetricsOverride", { width, height: phone ? 844 : width >= 2000 ? 1440 : 900, deviceScaleFactor: 1, mobile: phone });
    await cdp.send("Emulation.setTouchEmulationEnabled", { enabled: phone, maxTouchPoints: 5 });
    const loaded = cdp.once("Page.loadEventFired", loadTimeoutMs);
    await cdp.send("Page.navigate", { url: targetUrl });
    await loaded;
    await new Promise((r) => setTimeout(r, 250));
    // Walk the whole scroll once so content that renders on entry is present.
    await cdp.send("Runtime.evaluate", {
      expression: `(async () => { const h = () => document.documentElement.scrollHeight; for (let y = 0; y < h(); y += innerHeight) { scrollTo(0, y); await new Promise((r) => setTimeout(r, 80)); } scrollTo(0, 0); })()`,
      awaitPromise: true,
    });

    const evalRes = await cdp.send("Runtime.evaluate", {
      expression: `${probeSource}\n;window.__cognitiveProbe(${JSON.stringify({ draw: Boolean(shotsDir), scope })});`,
      returnByValue: true,
    });
    if (evalRes.exceptionDetails) throw new Error(`Probe error at ${width}px: ${evalRes.exceptionDetails.exception?.description || evalRes.exceptionDetails.text}`);
    const report = evalRes.result.value;

    if (shotsDir) {
      await new Promise((r) => setTimeout(r, 100));
      const base = (path.basename(targetArg).replace(/[^a-z0-9._-]+/gi, "_").replace(/\.html?$/i, "") || "page") + (theme ? `-${theme}` : "");
      // First screenful, then the whole scroll: once with the findings outlined, then clean to judge the design.
      const capture = async (suffix) => {
        const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
        const first = path.join(shotsDir, `${base}-${width}px${suffix}.png`);
        fs.writeFileSync(first, Buffer.from(shot.data, "base64"));
        const { cssContentSize } = await cdp.send("Page.getLayoutMetrics");
        const full = await cdp.send("Page.captureScreenshot", {
          format: "png",
          captureBeyondViewport: true,
          clip: { x: 0, y: 0, width, height: Math.min(Math.ceil(cssContentSize.height), 16000), scale: 1 },
        });
        const whole = path.join(shotsDir, `${base}-${width}px-full${suffix}.png`);
        fs.writeFileSync(whole, Buffer.from(full.data, "base64"));
        return [first, whole];
      };
      [report.screenshotMarked, report.screenshotFullMarked] = await capture("-marked");
      await cdp.send("Runtime.evaluate", { expression: `document.querySelectorAll("[data-cog-overlay]").forEach((el) => el.remove())` });
      await new Promise((r) => setTimeout(r, 50));
      [report.screenshot, report.screenshotFull] = await capture("");
    }
    reports.push(report);
  }
  cdp.close();

  if (jsonOnly) {
    console.log(JSON.stringify({ url: targetUrl, reports }, null, 2));
  } else {
    console.log(`\nCognitive probe â€” ${targetUrl}${theme ? ` (${theme})` : ""}`);
    if (!scope) console.log("Measured the whole page, app shell included. To judge only the piece you changed, pass --scope \"<selector>\".");
    for (const r of reports) printReport(r);
    console.log("\nThese are measurements, not verdicts: a motivated design choice outranks a note.\n");
  }
} finally {
  try { child.kill(); } catch {}
  try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch {}
}
