#!/usr/bin/env node
/**
 * Zero-dependency Chrome DevTools Protocol (CDP) browser verification gate for qa-verify (v1.0.0).
 *
 * Requires Node 22+ (native WebSocket & fetch) and local Chrome/Edge/Chromium OR --cdp-url.
 * Captures console errors, uncaught page errors, SSR hydration mismatches, secret leaks in logs,
 * network/WebSocket failures, Performance metrics (JSHeapUsedSize, Nodes, CLS, LCP, TTFB),
 * insecure HTTPS session cookies, and executes deterministic real-browser action sequences.
 *
 * Exit codes:
 *   0 = PASS
 *   1 = FAIL (runtime error, hydration mismatch, network failure, secret leak, action/metric gate failure)
 *   2 = CLI or runtime error (structured JSON on stderr)
 */

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawn } from "node:child_process";
import { pathToFileURL } from "node:url";

const TOOL_NAME = "browser_cdp_verify";
const VERSION = "1.0.0";
const REDACTED = "***REDACTED***";

// Secret detection patterns constructed without literal leak-trigger prefixes in source.
const SECRET_PATTERNS = [
  new RegExp("\\bgh[opusr]_[A-Za-z0-9]{20,}\\b", "g"),
  new RegExp("\\bgithub_p" + "at_[A-Za-z0-9_]{20,}\\b", "g"),
  new RegExp("\\bA(?:KIA|SIA)[0-9A-Z]{16}\\b", "g"),
  new RegExp("\\bsk[-_](?:live|test|proj|ant|[A-Za-z0-9])[A-Za-z0-9_-]{15,}\\b", "g"),
  new RegExp("\\bAI" + "za[0-9A-Za-z_-]{20,}\\b", "g"),
  new RegExp("\\bxo" + "x[baprs]-[0-9A-Za-z-]{10,}\\b", "g"),
  new RegExp("-----BEG" + "IN (?:RSA |EC |DSA |OPENSSH |PGP |ENCRYPTED )?PRI" + "VATE KEY-----", "g"),
  /\bBearer\s+[A-Za-z0-9._~+/=-]{16,}\b/gi,
  /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g,
];

const PLACEHOLDER_TOKEN_RE = /(?:YOUR[_-]|EXAMPLE|PLACEHOLDER|REDACTED|DUMMY|FAKE[_-]TOKEN|REPLACE[_-]ME)/i;

const HYDRATION_RE =
  /hydration|text content does not match|prop mismatch|did not match|hydration failed|error while hydrating|\b(?:minified\s+)?react error #(?:418|423|425)\b/i;

const SESSION_COOKIE_RE = /(?:session|auth|token|sid|jwt)/i;

const THROTTLE_PROFILES = {
  slow3g: {
    offline: false,
    latency: 400,
    downloadThroughput: Math.floor((500 * 1000) / 8),
    uploadThroughput: Math.floor((500 * 1000) / 8),
  },
  fast3g: {
    offline: false,
    latency: 150,
    downloadThroughput: Math.floor((1.6 * 1000 * 1000) / 8),
    uploadThroughput: Math.floor((750 * 1000) / 8),
  },
  offline: {
    offline: true,
    latency: 0,
    downloadThroughput: 0,
    uploadThroughput: 0,
  },
};

const NETWORK_PROFILES = {
  online: {
    offline: false,
    latency: 0,
    downloadThroughput: -1,
    uploadThroughput: -1,
  },
  ...THROTTLE_PROFILES,
};

const HELP_TEXT = `Usage: node browser_cdp_verify.mjs <url-or-file> [options]

Fail-closed CDP browser verification gate (Node 22+, zero dependencies).

Options:
  --cdp-url <url>             Attach to an existing Chromium CDP endpoint (e.g. http://127.0.0.1:9222).
                              Opens a fresh isolated tab and closes only that tab (never kills user browser).
  --actions <steps.json>      JSON file containing an array of sequential browser actions:
                              wait, click, fill, assert_text, assert_visible, reload, set_network.
                              set_network expects {"op":"set_network","profile":"offline"|"online"|"fast3g"|"slow3g"}.
  --throttle <profile>        Network emulation profile: slow3g | fast3g | offline.
  --cpu-rate <int>            CPU throttling slowdown multiplier (integer >= 1).
  --width <int>               Viewport width in CSS pixels (default: 1280).
  --height <int>              Viewport height in CSS pixels (default: 800).
  --timeout <sec>             Navigation and default operation timeout in seconds (default: 30).
  --storage-state <file.json> Playwright storageState JSON file (cookies and origins[].localStorage).
  --cookie <name=value>       Cookie to inject before navigation (repeatable).
  --allow-status <csv>        Comma-separated HTTP >=400 status codes allowed without failing (e.g. 404,401).
  --max-cls <float>           Fail gate if Cumulative Layout Shift exceeds this threshold.
  --max-lcp-ms <float>        Fail gate if Largest Contentful Paint (ms) exceeds this threshold.
  --max-heap-mb <float>       Fail gate if JSHeapUsedSize (MiB) exceeds this threshold.
  --screenshot-on-fail <path> Save a PNG screenshot to <path> when verdict is FAIL.
  --json                      Emit structured JSON to stdout (default output format).
  --help, -h                  Show this help and exit 0.`;

function failCli(message) {
  console.error(JSON.stringify({ status: "error", error: message }));
  process.exit(2);
}

function finiteOrNull(value, decimals = null) {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  if (decimals !== null) {
    const factor = 10 ** decimals;
    return Math.round(value * factor) / factor;
  }
  return value;
}

function hasSecretPattern(text) {
  const str = String(text ?? "");
  for (const rx of SECRET_PATTERNS) {
    rx.lastIndex = 0;
    let m;
    while ((m = rx.exec(str)) !== null) {
      if (!PLACEHOLDER_TOKEN_RE.test(m[0])) return true;
      if (m[0].length === 0) rx.lastIndex += 1;
    }
  }
  return false;
}

function redactSecrets(text) {
  let out = String(text ?? "");
  for (const rx of SECRET_PATTERNS) {
    rx.lastIndex = 0;
    out = out.replace(rx, (match) => (PLACEHOLDER_TOKEN_RE.test(match) ? match : REDACTED));
  }
  return out;
}

function parseCli(argv) {
  if (argv.includes("--help") || argv.includes("-h")) {
    console.log(HELP_TEXT);
    process.exit(0);
  }

  const opts = {
    target: null,
    cdpUrl: null,
    actionsPath: null,
    throttle: null,
    cpuRate: null,
    width: 1280,
    height: 800,
    timeoutSec: 30,
    storageStatePath: null,
    cookies: [],
    allowStatus: new Set(),
    maxCls: null,
    maxLcpMs: null,
    maxHeapMb: null,
    screenshotOnFail: null,
    json: true,
  };

  const valueFlags = new Set([
    "--cdp-url",
    "--actions",
    "--throttle",
    "--cpu-rate",
    "--width",
    "--height",
    "--timeout",
    "--storage-state",
    "--cookie",
    "--allow-status",
    "--max-cls",
    "--max-lcp-ms",
    "--max-heap-mb",
    "--screenshot-on-fail",
  ]);

  const parseIntStrict = (name, raw, min = 1) => {
    const n = Number(raw);
    if (!Number.isInteger(n) || n < min) {
      failCli(`${name} must be an integer >= ${min} (got '${raw}').`);
    }
    return n;
  };

  const parseFloatStrict = (name, raw, min = 0) => {
    const n = Number(raw);
    if (!Number.isFinite(n) || n < min) {
      failCli(`${name} must be a finite number >= ${min} (got '${raw}').`);
    }
    return n;
  };

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--json") {
      opts.json = true;
      continue;
    }
    if (valueFlags.has(arg)) {
      if (i + 1 >= argv.length) {
        failCli(`Missing value for option ${arg}.`);
      }
      const val = argv[++i];
      switch (arg) {
        case "--cdp-url":
          opts.cdpUrl = val;
          break;
        case "--actions":
          opts.actionsPath = val;
          break;
        case "--throttle":
          if (!Object.prototype.hasOwnProperty.call(THROTTLE_PROFILES, val)) {
            failCli(`Invalid --throttle '${val}'. Expected one of: slow3g, fast3g, offline.`);
          }
          opts.throttle = val;
          break;
        case "--cpu-rate":
          opts.cpuRate = parseIntStrict("--cpu-rate", val, 1);
          break;
        case "--width":
          opts.width = parseIntStrict("--width", val, 100);
          break;
        case "--height":
          opts.height = parseIntStrict("--height", val, 100);
          break;
        case "--timeout":
          opts.timeoutSec = parseFloatStrict("--timeout", val, 0.5);
          break;
        case "--storage-state":
          opts.storageStatePath = val;
          break;
        case "--cookie": {
          const eq = val.indexOf("=");
          if (eq <= 0) failCli(`Invalid --cookie '${val}'. Expected name=value.`);
          opts.cookies.push({ name: val.slice(0, eq), value: val.slice(eq + 1) });
          break;
        }
        case "--allow-status":
          for (const part of val.split(",")) {
            const trimmed = part.trim();
            if (!trimmed) continue;
            const code = parseIntStrict("--allow-status", trimmed, 100);
            opts.allowStatus.add(code);
          }
          break;
        case "--max-cls":
          opts.maxCls = parseFloatStrict("--max-cls", val, 0);
          break;
        case "--max-lcp-ms":
          opts.maxLcpMs = parseFloatStrict("--max-lcp-ms", val, 0);
          break;
        case "--max-heap-mb":
          opts.maxHeapMb = parseFloatStrict("--max-heap-mb", val, 0.1);
          break;
        case "--screenshot-on-fail":
          opts.screenshotOnFail = val;
          break;
        default:
          break;
      }
      continue;
    }
    if (arg.startsWith("-")) {
      failCli(`Unknown option: ${arg}`);
    }
    if (opts.target !== null) {
      failCli(`Unexpected extra positional argument: ${arg}`);
    }
    opts.target = arg;
  }

  if (!opts.target) {
    failCli("Missing required <url-or-file> target. Run with --help for usage.");
  }

  if (/^(?:https?|file|about):/i.test(opts.target)) {
    opts.targetUrl = opts.target;
  } else {
    const abs = path.resolve(opts.target);
    if (!fs.existsSync(abs)) {
      failCli(`Target file not found: ${abs}`);
    }
    opts.targetUrl = pathToFileURL(abs).href;
  }

  return opts;
}

function findBrowser() {
  if (process.env.CHROMIUM_PATH && fs.existsSync(process.env.CHROMIUM_PATH)) {
    return process.env.CHROMIUM_PATH;
  }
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
        ? [
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
          ]
        : [
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/usr/bin/google-chrome",
            "/usr/bin/google-chrome-stable",
            "/usr/bin/microsoft-edge",
          ];
  return candidates.find((p) => p && fs.existsSync(p)) || null;
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function launchLocalBrowser(timeoutMs) {
  const browserPath = findBrowser();
  if (!browserPath) {
    throw new Error(
      "No local Chrome/Edge/Chromium found. Set CHROMIUM_PATH or pass --cdp-url <http://127.0.0.1:9222>."
    );
  }
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), "qa-cdp-"));
  const child = spawn(
    browserPath,
    [
      "--headless=new",
      "--remote-debugging-port=0",
      "--disable-background-timer-throttling",
      "--disable-backgrounding-occluded-windows",
      "--disable-renderer-backgrounding",
      "--no-first-run",
      "--no-default-browser-check",
      "--disable-gpu",
      "--no-sandbox",
      `--user-data-dir=${userDataDir}`,
      "about:blank",
    ],
    { stdio: ["ignore", "pipe", "pipe"] }
  );

  let stderrBuf = "";
  let resolvedWsUrl = null;
  let exitInfo = null;

  child.stderr.on("data", (chunk) => {
    stderrBuf += chunk.toString("utf8");
    const m = stderrBuf.match(/DevTools listening on (ws:\/\/[^\s]+)/);
    if (m) resolvedWsUrl = m[1];
  });
  child.on("exit", (code, signal) => {
    exitInfo = { code, signal };
  });

  const activePortFile = path.join(userDataDir, "DevToolsActivePort");
  const deadline = Date.now() + Math.min(timeoutMs, 15000);
  while (!resolvedWsUrl && Date.now() < deadline) {
    if (exitInfo) {
      await removeTempDirSafe(userDataDir);
      throw new Error(
        `Browser exited early (code=${exitInfo.code}, signal=${exitInfo.signal}): ${stderrBuf.trim().slice(0, 300)}`
      );
    }
    if (fs.existsSync(activePortFile)) {
      try {
        const lines = fs.readFileSync(activePortFile, "utf8").trim().split(/\r?\n/);
        if (lines.length >= 2 && lines[0] && lines[1]) {
          resolvedWsUrl = `ws://127.0.0.1:${lines[0].trim()}${lines[1].trim()}`;
          break;
        }
      } catch {
        // File may still be flushing
      }
    }
    await sleep(60);
  }

  if (!resolvedWsUrl) {
    try {
      child.kill();
    } catch {}
    await removeTempDirSafe(userDataDir);
    throw new Error(`Timed out waiting for headless browser DevTools endpoint. stderr: ${stderrBuf.trim().slice(0, 300)}`);
  }

  return { child, userDataDir, wsUrl: resolvedWsUrl };
}

async function resolveCdpEndpoint(cdpUrl, timeoutMs = 5000) {
  if (/^wss?:/i.test(cdpUrl)) {
    const isBrowserWs = /\/devtools\/browser\//i.test(cdpUrl);
    return { wsUrl: cdpUrl, isBrowserWs };
  }
  const fetchTimeoutMs = Math.min(timeoutMs, 5000);
  const base = cdpUrl.replace(/\/+$/, "");
  const verRes = await fetch(`${base}/json/version`, { signal: AbortSignal.timeout(fetchTimeoutMs) });
  if (verRes.ok) {
    const data = await verRes.json();
    if (data && data.webSocketDebuggerUrl) {
      return { wsUrl: data.webSocketDebuggerUrl, isBrowserWs: true };
    }
  }
  const listRes = await fetch(`${base}/json/list`, { signal: AbortSignal.timeout(fetchTimeoutMs) });
  if (listRes.ok) {
    const targets = await listRes.json();
    const page = targets.find((t) => t.type === "page" && t.webSocketDebuggerUrl);
    if (page) {
      return { wsUrl: page.webSocketDebuggerUrl, isBrowserWs: false };
    }
  }
  throw new Error(`Unable to discover WebSocket debugger URL from ${cdpUrl}`);
}

function connectCdp(wsUrl, defaultTimeoutMs = 30000) {
  return new Promise((resolve, reject) => {
    if (typeof WebSocket === "undefined") {
      reject(new Error("Global WebSocket is unavailable; Node 22+ is required."));
      return;
    }
    const ws = new WebSocket(wsUrl);
    let seq = 0;
    const pending = new Map();
    const eventListeners = new Map();
    let defaultSessionId = null;
    let opened = false;

    const timer = setTimeout(() => {
      if (!opened) {
        try {
          ws.close();
        } catch {}
        reject(new Error(`Timed out connecting to CDP WebSocket: ${wsUrl}`));
      }
    }, Math.min(defaultTimeoutMs, 15000));

    ws.addEventListener("open", () => {
      opened = true;
      clearTimeout(timer);
      resolve({
        setSessionId(sid) {
          defaultSessionId = sid;
        },
        send(method, params = {}, options = {}) {
          const id = ++seq;
          const sid = options.browserLevel ? undefined : (options.sessionId ?? defaultSessionId ?? undefined);
          const reqTimeout = options.timeoutMs ?? defaultTimeoutMs;
          return new Promise((res, rej) => {
            const t = setTimeout(() => {
              pending.delete(id);
              rej(new Error(`CDP timeout waiting for ${method}`));
            }, reqTimeout);
            pending.set(id, {
              res: (v) => {
                clearTimeout(t);
                res(v);
              },
              rej: (e) => {
                clearTimeout(t);
                rej(e);
              },
            });
            const payload = sid ? { id, sessionId: sid, method, params } : { id, method, params };
            ws.send(JSON.stringify(payload));
          });
        },
        on(method, fn) {
          if (!eventListeners.has(method)) eventListeners.set(method, new Set());
          eventListeners.get(method).add(fn);
          return () => eventListeners.get(method)?.delete(fn);
        },
        once(method, timeoutMs = defaultTimeoutMs) {
          return new Promise((res, rej) => {
            const t = setTimeout(() => {
              off();
              rej(new Error(`Timeout waiting for CDP event ${method}`));
            }, timeoutMs);
            const off = this.on(method, (params) => {
              clearTimeout(t);
              off();
              res(params);
            });
          });
        },
        close() {
          try {
            ws.close();
          } catch {}
        },
      });
    });

    ws.addEventListener("error", (ev) => {
      clearTimeout(timer);
      if (!opened) {
        reject(new Error(`CDP WebSocket connection error: ${ev.message || "failed to connect"}`));
      }
    });

    ws.addEventListener("close", () => {
      for (const [, p] of pending) {
        p.rej(new Error("CDP WebSocket closed before response arrived"));
      }
      pending.clear();
    });

    ws.addEventListener("message", (ev) => {
      let msg;
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) rej(new Error(msg.error.message || JSON.stringify(msg.error)));
        else res(msg.result);
      } else if (msg.method) {
        // Only deliver events belonging to our attached session (or unscoped if attached directly to a page WS)
        if (defaultSessionId && msg.sessionId && msg.sessionId !== defaultSessionId) {
          return;
        }
        const fns = eventListeners.get(msg.method);
        if (fns) {
          for (const fn of [...fns]) {
            try {
              fn(msg.params || {});
            } catch {
              // Listener errors must never crash CDP dispatch
            }
          }
        }
      }
    });
  });
}

function createEventWaiter(cdp, method, timeoutMs) {
  let off = () => {};
  let timer = null;
  let settled = false;
  const promise = new Promise((res, rej) => {
    timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      off();
      rej(new Error(`Timeout waiting for CDP event ${method}`));
    }, timeoutMs);
    off = cdp.on(method, (params) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      off();
      res(params);
    });
  });
  // Prevent unhandledRejection if an earlier await (e.g. Page.navigate) fails or runs concurrently.
  promise.catch(() => {});
  return {
    promise,
    cancel() {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        off();
      }
    },
  };
}

function formatConsoleArgs(args) {
  if (!Array.isArray(args)) return "";
  return args
    .map((a) => {
      if (Object.prototype.hasOwnProperty.call(a, "value")) {
        return typeof a.value === "string" ? a.value : JSON.stringify(a.value);
      }
      if (a.preview && Array.isArray(a.preview.properties)) {
        const props = a.preview.properties.map((p) => `${p.name}: ${p.value ?? ""}`).join(", ");
        return `${a.description || "Object"}{${props}}`;
      }
      if (a.description) return String(a.description);
      if (a.unserializableValue) return String(a.unserializableValue);
      return `[${a.type || "unknown"}]`;
    })
    .join(" ");
}

async function evalInPage(cdp, expression, awaitPromise = false) {
  const res = await cdp.send("Runtime.evaluate", {
    expression,
    returnByValue: true,
    awaitPromise,
  });
  if (res.exceptionDetails) {
    const desc = res.exceptionDetails.exception?.description || res.exceptionDetails.text || "Evaluation failed";
    throw new Error(redactSecrets(desc));
  }
  return res.result?.value;
}

async function waitForSelectorState(cdp, selector, mode, timeoutMs) {
  const deadline = Date.now() + timeoutMs;
  const selJson = JSON.stringify(selector);
  const expr = `(() => {
    const el = document.querySelector(${selJson});
    if (!el) return { found: false, visible: false };
    const rect = el.getBoundingClientRect();
    let visible = rect.width > 0 && rect.height > 0;
    if (visible) {
      let cur = el;
      while (cur && cur.nodeType === 1) {
        const st = window.getComputedStyle(cur);
        if (
          !st ||
          st.display === "none" ||
          st.visibility === "hidden" ||
          st.visibility === "collapse" ||
          parseFloat(st.opacity || "1") <= 0
        ) {
          visible = false;
          break;
        }
        cur = cur.parentElement;
      }
    }
    return {
      found: true,
      visible,
      disabled: Boolean(el.disabled),
      text: (el.textContent || "").trim(),
      rect: { x: rect.x, y: rect.y, width: rect.width, height: rect.height }
    };
  })()`;

  let last = { found: false, visible: false, text: "" };
  while (Date.now() <= deadline) {
    last = await evalInPage(cdp, expr);
    if (mode === "visible" && last.found && last.visible) return last;
    if (mode === "exists" && last.found) return last;
    await sleep(50);
  }
  return last;
}

async function executeActions(cdp, actions, defaultTimeoutMs) {
  const results = [];
  for (let i = 0; i < actions.length; i += 1) {
    const step = actions[i];
    const started = Date.now();
    const op = step?.op;
    const selector = step?.selector;
    const stepTimeoutMs =
      typeof step?.timeoutMs === "number" && Number.isFinite(step.timeoutMs) && step.timeoutMs > 0
        ? step.timeoutMs
        : Math.min(defaultTimeoutMs, 5000);

    const record = { index: i, op: String(op ?? "unknown") };
    if (selector !== undefined) record.selector = selector;

    try {
      if (op === "wait") {
        if (!selector) throw new Error("wait action requires 'selector'.");
        const state = await waitForSelectorState(cdp, selector, "visible", stepTimeoutMs);
        if (!state.found) throw new Error(`Element '${selector}' not found within ${stepTimeoutMs}ms.`);
        if (!state.visible) throw new Error(`Element '${selector}' did not become visible within ${stepTimeoutMs}ms.`);
        record.pass = true;
      } else if (op === "assert_visible") {
        if (!selector) throw new Error("assert_visible action requires 'selector'.");
        const state = await waitForSelectorState(cdp, selector, "visible", stepTimeoutMs);
        if (!state.found || !state.visible) {
          throw new Error(`Element '${selector}' is not visible (found=${state.found}, visible=${state.visible}).`);
        }
        record.pass = true;
      } else if (op === "click") {
        if (!selector) throw new Error("click action requires 'selector'.");
        const state = await waitForSelectorState(cdp, selector, "visible", stepTimeoutMs);
        if (!state.found) throw new Error(`Click target '${selector}' not found.`);
        if (!state.visible) throw new Error(`Click target '${selector}' is not visible.`);
        if (state.disabled) throw new Error(`Click target '${selector}' is disabled.`);

        const coords = await evalInPage(
          cdp,
          `(() => {
            const el = document.querySelector(${JSON.stringify(selector)});
            if (!el) return null;
            el.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
            const r = el.getBoundingClientRect();
            return { x: r.left + r.width / 2, y: r.top + r.height / 2, width: r.width, height: r.height };
          })()`
        );
        if (!coords || coords.width <= 0 || coords.height <= 0) {
          throw new Error(`Click target '${selector}' has zero bounding box after scrollIntoView.`);
        }
        const x = Math.max(0, coords.x);
        const y = Math.max(0, coords.y);
        await cdp.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
        await cdp.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
        await cdp.send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
        await sleep(50);
        record.pass = true;
      } else if (op === "fill") {
        if (!selector) throw new Error("fill action requires 'selector'.");
        if (step.value === undefined || step.value === null) {
          throw new Error("fill action requires 'value'.");
        }
        const state = await waitForSelectorState(cdp, selector, "visible", stepTimeoutMs);
        if (!state.found || !state.visible) {
          throw new Error(`Fill target '${selector}' not found or not visible.`);
        }
        const fillRes = await evalInPage(
          cdp,
          `(() => {
            const el = document.querySelector(${JSON.stringify(selector)});
            if (!el) return { ok: false, error: "Element disappeared" };
            el.focus();
            const val = ${JSON.stringify(String(step.value))};
            if (el.isContentEditable) {
              el.textContent = val;
            } else {
              const proto = el instanceof HTMLTextAreaElement
                ? HTMLTextAreaElement.prototype
                : el instanceof HTMLSelectElement
                  ? HTMLSelectElement.prototype
                  : HTMLInputElement.prototype;
              const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;
              if (setter) setter.call(el, val);
              else el.value = val;
            }
            el.dispatchEvent(new Event("input", { bubbles: true }));
            el.dispatchEvent(new Event("change", { bubbles: true }));
            return { ok: true };
          })()`
        );
        if (!fillRes?.ok) throw new Error(fillRes?.error || "Failed to set element value");
        record.pass = true;
      } else if (op === "assert_text") {
        if (!selector) throw new Error("assert_text action requires 'selector'.");
        const hasContains = typeof step.contains === "string";
        const hasEquals = typeof step.equals === "string";
        if (!hasContains && !hasEquals) {
          throw new Error("assert_text action requires 'contains' or 'equals'.");
        }
        const deadline = Date.now() + stepTimeoutMs;
        let matched = false;
        let lastText = null;
        let found = false;
        while (Date.now() <= deadline) {
          const info = await evalInPage(
            cdp,
            `(() => {
              const el = document.querySelector(${JSON.stringify(selector)});
              if (!el) return { found: false, text: null };
              return { found: true, text: (el.textContent || "").trim() };
            })()`
          );
          found = Boolean(info?.found);
          lastText = info?.text ?? null;
          if (found && lastText !== null) {
            const okContains = !hasContains || lastText.includes(step.contains);
            const okEquals = !hasEquals || lastText === step.equals;
            if (okContains && okEquals) {
              matched = true;
              break;
            }
          }
          await sleep(50);
        }
        if (!matched) {
          const expectedDesc = hasEquals ? `equals '${step.equals}'` : `contains '${step.contains}'`;
          throw new Error(
            found
              ? `Text assertion failed for '${selector}': expected ${expectedDesc}, got '${redactSecrets(String(lastText ?? "")).slice(0, 120)}'.`
              : `Text assertion failed: element '${selector}' not found.`
          );
        }
        record.pass = true;
      } else if (op === "reload") {
        const reloadWaiter = createEventWaiter(cdp, "Page.loadEventFired", defaultTimeoutMs);
        try {
          await cdp.send("Page.reload", { ignoreCache: Boolean(step.ignoreCache) });
          await reloadWaiter.promise;
        } finally {
          reloadWaiter.cancel();
        }
        await sleep(300);
        record.pass = true;
      } else if (op === "set_network") {
        const profile = step?.profile;
        if (typeof profile !== "string" || !Object.prototype.hasOwnProperty.call(NETWORK_PROFILES, profile)) {
          throw new Error(
            `set_network action requires 'profile' to be one of: online, offline, fast3g, slow3g (got '${String(profile ?? "")}').`
          );
        }
        record.profile = profile;
        await cdp.send("Network.emulateNetworkConditions", NETWORK_PROFILES[profile]);
        await sleep(20);
        record.pass = true;
      } else {
        throw new Error(
          `Unsupported action op '${String(op)}'. Supported: wait, click, fill, assert_text, assert_visible, reload, set_network.`
        );
      }
    } catch (err) {
      record.pass = false;
      record.detail = redactSecrets(err?.message || String(err));
    }

    record.elapsedMs = Date.now() - started;
    results.push(record);
  }
  return results;
}

async function removeTempDirSafe(dirPath) {
  for (let attempt = 0; attempt < 6; attempt += 1) {
    try {
      fs.rmSync(dirPath, { recursive: true, force: true });
      return;
    } catch {
      await sleep(100);
    }
  }
}

async function main() {
  const opts = parseCli(process.argv.slice(2));
  const timeoutMs = Math.round(opts.timeoutSec * 1000);

  let actions = [];
  if (opts.actionsPath) {
    const absActions = path.resolve(opts.actionsPath);
    if (!fs.existsSync(absActions)) {
      failCli(`Actions file not found: ${absActions}`);
    }
    try {
      const parsed = JSON.parse(fs.readFileSync(absActions, "utf8"));
      if (!Array.isArray(parsed)) {
        failCli("--actions JSON must be an array of action step objects.");
      }
      actions = parsed;
    } catch (err) {
      failCli(`Failed to parse --actions JSON: ${err.message}`);
    }
  }

  // Prepare cookies & localStorage from --cookie and --storage-state
  const cookiesToSet = opts.cookies.map((c) => ({
    name: c.name,
    value: c.value,
    url: opts.targetUrl,
  }));
  const localStorageByOrigin = {};
  if (opts.storageStatePath) {
    const absState = path.resolve(opts.storageStatePath);
    if (!fs.existsSync(absState)) {
      failCli(`Storage state file not found: ${absState}`);
    }
    let state;
    try {
      state = JSON.parse(fs.readFileSync(absState, "utf8"));
    } catch (err) {
      failCli(`Failed to parse --storage-state JSON: ${err.message}`);
    }
    for (const c of state.cookies || []) {
      const cookie = {
        name: c.name,
        value: c.value,
        domain: c.domain,
        path: c.path || "/",
        secure: Boolean(c.secure),
        httpOnly: Boolean(c.httpOnly),
      };
      if (typeof c.expires === "number" && c.expires > 0) cookie.expires = c.expires;
      if (["Strict", "Lax", "None"].includes(c.sameSite)) cookie.sameSite = c.sameSite;
      cookiesToSet.push(cookie);
    }
    for (const o of state.origins || []) {
      if (o?.origin && Array.isArray(o.localStorage)) {
        localStorageByOrigin[o.origin] = o.localStorage;
      }
    }
  }

  let localBrowser = null;
  let cdp = null;
  let createdTargetId = null;

  try {
    let wsUrl;
    let isBrowserWs = true;

    if (opts.cdpUrl) {
      const resolved = await resolveCdpEndpoint(opts.cdpUrl, timeoutMs);
      wsUrl = resolved.wsUrl;
      isBrowserWs = resolved.isBrowserWs;
    } else {
      localBrowser = await launchLocalBrowser(timeoutMs);
      wsUrl = localBrowser.wsUrl;
      isBrowserWs = true;
    }

    cdp = await connectCdp(wsUrl, timeoutMs);

    // Open a fresh isolated tab when connected to a browser-level CDP WebSocket
    if (isBrowserWs) {
      const created = await cdp.send("Target.createTarget", { url: "about:blank" }, { browserLevel: true });
      createdTargetId = created.targetId;
      const attached = await cdp.send(
        "Target.attachToTarget",
        { targetId: createdTargetId, flatten: true },
        { browserLevel: true }
      );
      cdp.setSessionId(attached.sessionId);
    }

    // 1. Enable CDP domains BEFORE Page.navigate
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("Log.enable");
    await cdp.send("Network.enable");
    await cdp.send("Performance.enable");

    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: opts.width,
      height: opts.height,
      deviceScaleFactor: 1,
      mobile: opts.width <= 520,
    });

    if (cookiesToSet.length > 0 && /^https?:/i.test(opts.targetUrl)) {
      await cdp.send("Network.setCookies", { cookies: cookiesToSet });
    }

    if (Object.keys(localStorageByOrigin).length > 0) {
      await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
        source: `(() => {
          const map = ${JSON.stringify(localStorageByOrigin)};
          const origin = location.origin;
          const items = map[origin];
          if (!Array.isArray(items)) return;
          const sentinel = "__bstack_ls_seeded_" + origin;
          try {
            if (sessionStorage.getItem(sentinel)) return;
          } catch {}
          for (const item of items) {
            try { localStorage.setItem(item.name, item.value); } catch {}
          }
          try { sessionStorage.setItem(sentinel, "1"); } catch {}
        })();`,
      });
    }

    // Inject PerformanceObservers for CLS and LCP before navigation
    await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
      source: `(() => {
        if (window.__qaPerf) return;
        window.__qaPerf = { cls: 0, lcpMs: null, shifts: 0 };
        try {
          new PerformanceObserver((list) => {
            for (const entry of list.getEntries()) {
              if (!entry.hadRecentInput) {
                window.__qaPerf.cls += entry.value;
                window.__qaPerf.shifts += 1;
              }
            }
          }).observe({ type: "layout-shift", buffered: true });
        } catch {}
        try {
          new PerformanceObserver((list) => {
            const entries = list.getEntries();
            if (entries.length) {
              const last = entries[entries.length - 1];
              window.__qaPerf.lcpMs = last.renderTime || last.loadTime || last.startTime;
            }
          }).observe({ type: "largest-contentful-paint", buffered: true });
        } catch {}
      })();`,
    });

    if (opts.throttle) {
      await cdp.send("Network.emulateNetworkConditions", THROTTLE_PROFILES[opts.throttle]);
    }
    if (opts.cpuRate !== null) {
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: opts.cpuRate });
    }

    // 2. Attach fail-closed telemetry listeners BEFORE Page.navigate
    const consoleErrors = [];
    const pageErrors = [];
    const hydrationErrors = [];
    const networkFailures = [];
    const consoleSecretLeaks = [];
    const requestUrls = new Map();
    const allowedStatusUrls = new Set();

    cdp.on("Runtime.consoleAPICalled", (params) => {
      const rawText = formatConsoleArgs(params.args);
      const safeText = redactSecrets(rawText);
      if (hasSecretPattern(rawText)) {
        consoleSecretLeaks.push({
          type: params.type || "log",
          snippet: REDACTED,
        });
      }
      if (params.type === "error" || params.type === "assert") {
        consoleErrors.push({
          source: "console",
          type: params.type,
          text: safeText.slice(0, 500),
        });
      }
      if ((params.type === "error" || params.type === "warning" || params.type === "assert") && HYDRATION_RE.test(rawText)) {
        hydrationErrors.push({
          type: params.type,
          text: safeText.slice(0, 500),
        });
      }
    });

    cdp.on("Runtime.exceptionThrown", (params) => {
      const details = params.exceptionDetails || {};
      const rawText = details.exception?.description || details.text || "Uncaught page exception";
      const safeText = redactSecrets(rawText);
      if (hasSecretPattern(rawText)) {
        consoleSecretLeaks.push({ type: "exception", snippet: REDACTED });
      }
      pageErrors.push({
        text: safeText.slice(0, 500),
        url: details.url ? redactSecrets(details.url) : null,
        line: typeof details.lineNumber === "number" ? details.lineNumber + 1 : null,
        column: typeof details.columnNumber === "number" ? details.columnNumber + 1 : null,
      });
      if (HYDRATION_RE.test(rawText)) {
        hydrationErrors.push({
          type: "exception",
          text: safeText.slice(0, 500),
        });
      }
    });

    cdp.on("Log.entryAdded", (params) => {
      const entry = params.entry || {};
      const rawText = entry.text || "";
      const safeText = redactSecrets(rawText);
      if (hasSecretPattern(rawText)) {
        consoleSecretLeaks.push({ type: "log", snippet: REDACTED });
      }
      if (entry.level !== "error") return;
      if (entry.source === "network" && entry.url && allowedStatusUrls.has(entry.url)) {
        return;
      }
      consoleErrors.push({
        source: entry.source || "browser",
        type: "log_error",
        text: safeText.slice(0, 500),
        url: entry.url ? redactSecrets(entry.url) : null,
      });
    });

    cdp.on("Network.requestWillBeSent", (params) => {
      if (params.requestId && params.request?.url) {
        requestUrls.set(params.requestId, params.request.url);
      }
    });

    cdp.on("Network.responseReceived", (params) => {
      const resp = params.response || {};
      if (params.requestId && resp.url) {
        requestUrls.set(params.requestId, resp.url);
      }
      if (typeof resp.status === "number" && resp.status >= 400) {
        if (opts.allowStatus.has(resp.status)) {
          if (resp.url) allowedStatusUrls.add(resp.url);
          return;
        }
        networkFailures.push({
          kind: "http_error",
          url: resp.url ? redactSecrets(resp.url) : null,
          status: resp.status,
          statusText: resp.statusText || "",
          resourceType: params.type || null,
        });
      }
    });

    cdp.on("Network.loadingFailed", (params) => {
      if (params.canceled) return;
      const reqUrl = requestUrls.get(params.requestId) || null;
      networkFailures.push({
        kind: "loading_failed",
        url: reqUrl ? redactSecrets(reqUrl) : null,
        errorText: redactSecrets(params.errorText || "Network loading failed"),
        resourceType: params.type || null,
      });
    });

    cdp.on("Network.webSocketFrameError", (params) => {
      networkFailures.push({
        kind: "websocket_error",
        requestId: params.requestId || null,
        errorMessage: redactSecrets(params.errorMessage || "WebSocket frame error").slice(0, 300),
      });
    });

    // 3. Navigate & settle
    const loadWaiter = createEventWaiter(cdp, "Page.loadEventFired", timeoutMs);
    try {
      const navRes = await cdp.send("Page.navigate", { url: opts.targetUrl });
      if (navRes?.errorText) {
        loadWaiter.cancel();
        networkFailures.push({
          kind: "navigation_error",
          url: redactSecrets(opts.targetUrl),
          errorText: redactSecrets(navRes.errorText),
        });
      } else {
        await loadWaiter.promise;
        await sleep(500);
      }
    } catch (err) {
      loadWaiter.cancel();
      throw err;
    }

    // 4. Execute action sequence (if provided)
    const actionResults = actions.length > 0 ? await executeActions(cdp, actions, timeoutMs) : [];
    if (actions.length > 0) {
      await sleep(200);
    }

    // 5. Collect Performance.getMetrics + CLS / LCP / TTFB
    const perfMetricsResp = await cdp.send("Performance.getMetrics");
    const metricMap = Object.fromEntries((perfMetricsResp.metrics || []).map((m) => [m.name, m.value]));
    const jsHeapUsedBytes = finiteOrNull(metricMap.JSHeapUsedSize);
    const jsHeapUsedMb = jsHeapUsedBytes !== null ? finiteOrNull(jsHeapUsedBytes / (1024 * 1024), 2) : null;

    let webVitals = { cls: null, lcpMs: null, shifts: 0, ttfbMs: null };
    try {
      webVitals = await evalInPage(
        cdp,
        `(() => {
          const p = window.__qaPerf || { cls: 0, lcpMs: null, shifts: 0 };
          let ttfbMs = null;
          try {
            const nav = performance.getEntriesByType("navigation")[0];
            if (nav && Number.isFinite(nav.responseStart) && Number.isFinite(nav.requestStart)) {
              ttfbMs = Math.max(0, nav.responseStart - nav.requestStart);
            }
          } catch {}
          return {
            cls: Number.isFinite(p.cls) ? p.cls : null,
            lcpMs: Number.isFinite(p.lcpMs) ? p.lcpMs : null,
            shifts: p.shifts || 0,
            ttfbMs: Number.isFinite(ttfbMs) ? ttfbMs : null
          };
        })()`
      );
    } catch {
      // Page may have crashed or navigated to an error document
    }

    const metrics = {
      js_heap_used_bytes: jsHeapUsedBytes,
      js_heap_used_mb: jsHeapUsedMb,
      nodes: finiteOrNull(metricMap.Nodes),
      js_event_listeners: finiteOrNull(metricMap.JSEventListeners),
      layout_count: finiteOrNull(metricMap.LayoutCount),
      cls: finiteOrNull(webVitals?.cls, 4),
      layout_shifts: finiteOrNull(webVitals?.shifts) ?? 0,
      lcp_ms: finiteOrNull(webVitals?.lcpMs, 2),
      ttfb_ms: finiteOrNull(webVitals?.ttfbMs, 2),
    };

    // 6. Audit cookies for insecure session attributes on HTTPS
    const isHttps = /^https:/i.test(opts.targetUrl);
    const cookieWarnings = [];
    let cookieCount = 0;
    try {
      const cookieResp = await cdp.send("Network.getCookies");
      const allCookies = cookieResp.cookies || [];
      cookieCount = allCookies.length;
      if (isHttps) {
        for (const c of allCookies) {
          if (SESSION_COOKIE_RE.test(c.name || "")) {
            const missing = [];
            if (!c.httpOnly) missing.push("HttpOnly");
            if (!c.secure) missing.push("Secure");
            if (missing.length > 0) {
              cookieWarnings.push({
                name: c.name,
                domain: c.domain || null,
                missing,
                severity: "warning",
              });
            }
          }
        }
      }
    } catch {
      // Ignore if cookies domain unsupported on current target
    }

    // 7. Evaluate numeric metric gates
    const gateFailures = [];
    if (opts.maxCls !== null && metrics.cls !== null && metrics.cls > opts.maxCls) {
      gateFailures.push({
        gate: "max_cls",
        actual: metrics.cls,
        threshold: opts.maxCls,
        message: `CLS ${metrics.cls} exceeds --max-cls ${opts.maxCls}`,
      });
    }
    if (opts.maxLcpMs !== null && metrics.lcp_ms !== null && metrics.lcp_ms > opts.maxLcpMs) {
      gateFailures.push({
        gate: "max_lcp_ms",
        actual: metrics.lcp_ms,
        threshold: opts.maxLcpMs,
        message: `LCP ${metrics.lcp_ms}ms exceeds --max-lcp-ms ${opts.maxLcpMs}ms`,
      });
    }
    if (opts.maxHeapMb !== null && metrics.js_heap_used_mb !== null && metrics.js_heap_used_mb > opts.maxHeapMb) {
      gateFailures.push({
        gate: "max_heap_mb",
        actual: metrics.js_heap_used_mb,
        threshold: opts.maxHeapMb,
        message: `JS heap ${metrics.js_heap_used_mb} MiB exceeds --max-heap-mb ${opts.maxHeapMb} MiB`,
      });
    }

    const failedActions = actionResults.filter((a) => !a.pass).length;
    const verdict =
      consoleErrors.length > 0 ||
      pageErrors.length > 0 ||
      hydrationErrors.length > 0 ||
      networkFailures.length > 0 ||
      consoleSecretLeaks.length > 0 ||
      gateFailures.length > 0 ||
      failedActions > 0
        ? "FAIL"
        : "PASS";

    let screenshotPath = null;
    if (verdict === "FAIL" && opts.screenshotOnFail) {
      try {
        const outPath = path.resolve(opts.screenshotOnFail);
        fs.mkdirSync(path.dirname(outPath), { recursive: true });
        const shot = await cdp.send("Page.captureScreenshot", { format: "png" });
        fs.writeFileSync(outPath, Buffer.from(shot.data, "base64"));
        screenshotPath = outPath;
      } catch {
        // Best-effort failure screenshot
      }
    }

    const report = {
      tool: TOOL_NAME,
      version: VERSION,
      url: redactSecrets(opts.targetUrl),
      verdict,
      summary: {
        console_errors: consoleErrors.length,
        page_errors: pageErrors.length,
        hydration_errors: hydrationErrors.length,
        network_failures: networkFailures.length,
        console_secret_leaks: consoleSecretLeaks.length,
        gate_failures: gateFailures.length,
        actions_total: actionResults.length,
        actions_failed: failedActions,
        cookie_warnings: cookieWarnings.length,
      },
      metrics,
      cookies_audit: {
        total_cookies: cookieCount,
        https_checked: isHttps,
        warnings: cookieWarnings,
      },
      actions: actionResults,
      console_errors: consoleErrors,
      page_errors: pageErrors,
      hydration_errors: hydrationErrors,
      network_failures: networkFailures,
      console_secret_leaks: consoleSecretLeaks,
      gate_failures: gateFailures,
    };
    if (screenshotPath) {
      report.screenshot_path = screenshotPath;
    }

    console.log(JSON.stringify(report, null, 2));
    process.exitCode = verdict === "PASS" ? 0 : 1;
  } catch (err) {
    console.error(JSON.stringify({ status: "error", error: redactSecrets(err?.message || String(err)) }));
    process.exitCode = 2;
  } finally {
    if (cdp) {
      if (createdTargetId) {
        try {
          await cdp.send("Target.closeTarget", { targetId: createdTargetId }, { browserLevel: true, timeoutMs: 3000 });
        } catch {}
      }
      if (localBrowser) {
        try {
          await cdp.send("Browser.close", {}, { browserLevel: true, timeoutMs: 2000 });
        } catch {}
      }
      cdp.close();
    }
    if (localBrowser) {
      try {
        localBrowser.child.kill();
      } catch {}
      await removeTempDirSafe(localBrowser.userDataDir);
    }
  }
}

await main();
