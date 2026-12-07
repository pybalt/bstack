# 04 — Live Browser, Playwright & Chrome DevTools Protocol (CDP) QA

> Rendering HTTP `200` HTML proves nothing about client hydration, live console/network errors, cookie security, throttled performance, or memory leaks. Verify real browser behavior fail-closed with Playwright + CDP.

---

## 1. Playwright + CDP Architecture: `chromium.launch()` + `newCDPSession` vs `connectOverCDP`

Choose the right browser connection topology before running live QA:

| Dimension | Mode A: `chromium.launch()` + `context.newCDPSession(page)` *(Default)* | Mode B: `chromium.connectOverCDP('http://127.0.0.1:9222')` *(Attach Only)* |
| :--- | :--- | :--- |
| **Best For** | CI pipelines, repeatable local QA, isolated headless/headed runs, perf/heap budgets | Already-authenticated enterprise/SSO Chrome sessions, Chrome extensions, Electron/WebView debugging |
| **Protocol Fidelity** | **Full Playwright server protocol** + direct raw CDP access per page | **Lower-fidelity raw CDP** (subtle differences in routing, auto-waiting, and tracing) |
| **Context Isolation** | Clean `BrowserContext` per test by default | Exposes shared `browser.contexts()[0]` (**context bleed risk**, `qa/cdp-disconnect-vs-close`) |
| **Teardown Law** | `await browser.close()` cleanly shuts down managed Chromium | **Playwright `connectOverCDP`:** close only your own pages (`await page.close()`), then call `await browser.close()` (cleans up Playwright-created contexts and disconnects without killing external Chrome). **Raw CDP / Puppeteer:** **NEVER** send CDP `Browser.close` (kills the host browser); close only your isolated tab via `Target.closeTarget` and close the WebSocket (`ws.close()`), as `scripts/browser_cdp_verify.mjs --cdp-url` does (`qa/cdp-disconnect-vs-close`) |

### Mandatory Chromium Launch & Attach Invariants

1. **Dedicated User Data Dir for Remote Debugging:** Modern Chrome refuses `--remote-debugging-port=9222` on the default OS user profile. Launch attachable Chrome explicitly with a dedicated profile:
   ```bash
   chrome --remote-debugging-port=9222 --user-data-dir=/tmp/qa-chrome-profile
   ```
2. **Prevent Headless / Background Timer & WebSocket Stalls (`qa/headless-background-ws-stall`):** Chromium throttles timers and `requestAnimationFrame` in headless or occluded windows, causing silent WebSocket/SSE heartbeat drops and false timeouts. Launch managed QA Chromium with:
   ```ts
   const browser = await chromium.launch({
     args: [
       '--disable-background-timer-throttling',
       '--disable-backgrounding-occluded-windows',
       '--disable-renderer-backgrounding',
     ],
   });
   ```
3. **Avoid Default Context Bleed & Safe Detach (`qa/cdp-disconnect-vs-close`):** When attaching via Playwright `chromium.connectOverCDP(...)`, inspect whether you need the host profile's cookies (`browser.contexts()[0]`) or an isolated session (`await browser.newContext()`), never leave test mutations behind in a user's persistent profile, close only your own pages (`await page.close()`), and call `await browser.close()` (which cleans up Playwright-created contexts and disconnects without killing external Chrome). With **raw CDP** (or Puppeteer), **NEVER** send CDP `Browser.close` — close only your isolated tab via `Target.closeTarget` and call `ws.close()`.

---

## 2. Playwright 1.49–1.60 Frontier Patterns

### User-Facing Locator Hierarchy
Query elements the way assistive tech and real users find them:
1. `page.getByRole('button', { name: 'Pay now' })` *(first choice — validates semantic HTML + accessible name)*
2. `page.getByLabel('Email address')` / `page.getByPlaceholder(...)`
3. `page.getByText(...)` *(non-interactive landmarks / status messages)*
4. `page.getByTestId('invoice-row')` *(fallback only when no semantic role/label applies)*
- **Forbidden:** Brittle DOM chains (`div > span:nth-child(3)`), XPath, or styling/Tailwind utility classes (`.bg-slate-900`).

### Semantic ARIA Snapshots (`toMatchAriaSnapshot()`)
Introduced for locators in **Playwright v1.49** and expanded to `page` in **v1.60**, `toMatchAriaSnapshot()` verifies the accessibility tree (roles, accessible names, headings, states like `[disabled]`/`[checked]`/`[expanded]`) as compact YAML:
- **Auto-retries** like web-first assertions (zero manual waits needed).
- **Immune** to CSS refactors, Tailwind class churn, and cross-OS font-rendering pixel diffs.
- **Scoping Rule:** Always scope to a semantic container (e.g., `page.getByRole('region', { name: 'Order Summary' })`) rather than snapshotting the entire document body.

```ts
await expect(page.getByRole('region', { name: 'Order Summary' })).toMatchAriaSnapshot(`
  - region "Order Summary":
    - heading "Total" [level=2]
    - text: "$42.00"
    - button "Confirm Order"
`);
```

### `page.clock` Strict Ordering Invariant (`qa/post-nav-clock-install`)
**ALWAYS call `await page.clock.install(...)` BEFORE `await page.goto(url)`.** Calling `install()` after navigation allows SPA frameworks and libraries to cache references to native `setTimeout`/`Date` during page bootstrap, creating nondeterministic timer flakes (flagged by `scripts/test_integrity_audit.py` `QA006`).

- Use `page.clock.setFixedTime('2026-06-01T12:00:00Z')` when you need deterministic timestamps without freezing timer queues.
- Use `page.clock.install()` + `page.clock.fastForward('05:00')` (or `runFor(5000)`) to test debounces, polling loops, toast auto-dismissal, and session expiry deterministically without wall-clock waiting.
- **Mandatory Sequence:** `install()` -> `goto()` -> `fastForward()` / `runFor()` -> `expect(scopedRegion).toMatchAriaSnapshot(...)`.

### Auth Reuse, Network Interception & Tracing
- **`storageState` Auth Reuse:** Log in once in a setup fixture, persist `storageState` JSON, and load it per context instead of replaying UI login forms on every test.
- **3rd-Party-Only Interception:** Use `page.route()` ONLY to stub unstable/paid **external 3rd-party APIs** (payment widgets, maps, analytics). **NEVER mock your own backend API in E2E QA.**
- **Trace Diagnostics (`trace: 'on-first-retry'`):** Capture full DOM/network/console traces on failure for rapid debugging without hiding chronic flakes under permanent multi-retry crutches (`qa/retry-crutch-masking`).

---

## 3. Pre-Navigation Fail-Closed Fixtures & Hydration Verification

Attaching error listeners **after** `page.goto()` misses bootstrap exceptions, SSR hydration mismatches, and early failed network/asset requests (`qa/late-browser-listeners`). Always attach listeners **before** navigation, then verify **post-hydration interactivity**:

```ts
const errors: string[] = [];
const HYDRATION_RE = /hydration|did not match|text content does not match|react error #(418|423|425)/i;

// Attach ALL listeners BEFORE page.goto()
page.on('pageerror', (err) => errors.push(`pageerror: ${err.message}`));
page.on('console', (msg) => {
  const txt = msg.text();
  if (msg.type() === 'error' || HYDRATION_RE.test(txt)) {
    errors.push(`console.${msg.type()}: ${txt}`);
  }
});
page.on('response', (res) => {
  if (res.status() >= 400 && !allowedStatuses.has(res.status())) {
    errors.push(`http ${res.status()}: ${res.url()}`);
  }
});

await page.goto(url, { waitUntil: 'domcontentloaded' });

// Prove real client hydration (not dead SSR HTML): trigger a stateful UI interaction
await page.getByRole('tab', { name: 'Details' }).click();
await expect(page.getByRole('tabpanel', { name: 'Details' })).toBeVisible();
expect(errors, 'Zero runtime/hydration/network errors').toEqual([]);
```

---

## 4. Direct CDP Verification Playbook (`newCDPSession(page)`)

Use a page-scoped CDP session (`const cdp = await page.context().newCDPSession(page)`) to verify runtime invariants Playwright high-level APIs do not expose directly:

### A. Network & CPU Throttling (`workers: 1` Isolated Perf Project!)
Simulate constrained mobile/offline conditions directly in Chromium:
- `await cdp.send('Network.enable')` + `Network.emulateNetworkConditions` (`slow3g`, `fast3g`, or `offline: true` to prove graceful offline banners and zero uncaught rejections).
- `await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 })` (4× slowdown simulating mid-tier mobile devices).
- **Mandatory Isolation Rule:** CDP throttling is Chromium-only and sensitive to host CPU contention. ALWAYS isolate throttled and Web-Vitals specs into a dedicated Playwright project with **`workers: 1`**.

### B. Performance Metrics & Web Vitals (`Performance.getMetrics`)
- Enable `Performance.enable`, run **3–5 stabilized iterations** (discarding cold first load), and evaluate the **median** for `JSHeapUsedSize`, `Nodes`, `LayoutCount`, and `TaskDuration`, paired with in-page `PerformanceObserver` budgets for **LCP** and **CLS**.

### C. Heap & DOM Node Leak Verification (`HeapProfiler`)
Verify interactive modals, drawers, route transitions, and live charts do not leak memory or detached DOM nodes:
1. Navigate to steady state -> `await cdp.send('HeapProfiler.collectGarbage')` -> record baseline `JSHeapUsedSize` and `Nodes` from `Performance.getMetrics`.
2. Execute `10` identical open/close or route-switch cycles.
3. Force GC again -> assert heap growth stays within budget (e.g., `< 5–10 MB` delta) and `Nodes` returns near baseline.
- **CRITICAL Streaming Rule (`qa/heap-snapshot-ram-oom`):** When dumping a full `.heapsnapshot` via `HeapProfiler.takeHeapSnapshot`, ALWAYS stream `HeapProfiler.addHeapSnapshotChunk` chunks directly to a disk `WriteStream` — **NEVER concatenate chunks into an in-memory string/array** (which crashes the runner with OOM on real SPAs).

### D. Cookie Flags & WebSocket / SSE Frame Inspection
- **Cookie Security:** Call `await cdp.send('Network.getCookies')` to assert auth/session cookies enforce `httpOnly: true`, `secure: true` (over HTTPS), and explicit `sameSite` (`Lax`/`Strict`), while verifying zero tokens leak into `localStorage` or DOM nodes.
- **WebSocket / SSE Health:** With `Network.enable`, subscribe to `Network.webSocketFrameSent`, `Network.webSocketFrameReceived`, and `Network.webSocketFrameError` to prove realtime streams connect, exchange valid heartbeats/payloads, and survive reconnects without silent stalls.

---

## 5. Copy-Ready `scripts/browser_cdp_verify.mjs` Cookbook

`scripts/browser_cdp_verify.mjs` is a zero-dependency raw-CDP verifier that executes fail-closed pre-nav console/hydration/`pageerror`/HTTP `>= 400`/secret checks, scripted actions, CDP throttling, Web Vitals (CLS/LCP), and JS heap budgets in one deterministic command:

```bash
# 1. Desktop live verification with CLS, LCP, and JS heap budgets + failure screenshot
node scripts/browser_cdp_verify.mjs http://127.0.0.1:3000/checkout \
  --width 1280 --height 800 --timeout 30 \
  --max-cls 0.1 --max-lcp-ms 2500 --max-heap-mb 250 \
  --screenshot-on-fail artifacts/checkout-fail.png --json

# 2. Mobile viewport under pre-navigation Fast 3G/Slow 3G + 4x CPU throttling + actions
node scripts/browser_cdp_verify.mjs http://127.0.0.1:3000/checkout \
  --width 390 --height 844 --throttle fast3g --cpu-rate 4 \
  --actions qa-steps.json --storage-state auth-state.json --json

# 3. Online-to-offline resilience on a fresh profile (load online first, then switch via set_network)
#    offline-steps.json:
#    [{"op":"set_network","profile":"offline"}, {"op":"click","selector":"#sync"},
#     {"op":"assert_text","selector":"#status","contains":"Offline"}, {"op":"set_network","profile":"online"}]
node scripts/browser_cdp_verify.mjs http://127.0.0.1:3000/dashboard \
  --actions offline-steps.json --allow-status 503 --timeout 15 --json

# 4. Pre-cached Service Worker / reused --cdp-url offline boot (use --throttle offline ONLY when doc is pre-cached)
node scripts/browser_cdp_verify.mjs http://127.0.0.1:3000/dashboard \
  --cdp-url http://127.0.0.1:9222 --throttle offline --allow-status 404,503 --timeout 15 --json

# 5. Attach to an existing remote-debugging Chrome session (Target.closeTarget + ws.close(); never Browser.close)
node scripts/browser_cdp_verify.mjs http://127.0.0.1:3000/admin \
  --cdp-url http://127.0.0.1:9222 --cookie session_env=staging --json
```

*Valid flags:* `<url-or-file>`, `--cdp-url`, `--actions` (supports `{ "op": "set_network", "profile": "offline" | "online" | "fast3g" | "slow3g" }` to transition network state mid-flow on a fresh headless profile without failing initial document navigation), `--throttle` (`fast3g|slow3g` for pre-navigation slow network emulation; `offline` only for pre-cached Service Worker / `--cdp-url` reuse), `--cpu-rate`, `--width`, `--height`, `--timeout`, `--storage-state`, `--cookie`, `--allow-status`, `--max-cls`, `--max-lcp-ms`, `--max-heap-mb`, `--screenshot-on-fail`, `--json`.

---

## 6. Non-Browser Behavioral QA Matrix (Cross-Links Only)

| Surface | Live Behavioral Verification Focus | Cross-Link Owner (Do Not Duplicate) |
| :--- | :--- | :--- |
| **Visual / A11y / Layout** | APCA contrast, tap targets, responsive visual traps, `audit_cdp.mjs` | `uiux` |
| **Backend / API / DB** | Real local or Tier A/B endpoints (`environment`): valid payload, `4xx`, `401/403`, idempotency, persisted DB state | `backend` (Testcontainers, `oasdiff`, Schemathesis, N+1 SQL) |
| **CLI / Scripts** | Real invocation with valid fixtures, invalid flags, missing files, `--dry-run`; verify exact exit codes + stdout/stderr schemas | `qa-verify` (`references/06-rdd-receipts-and-closure.md`) |
| **Data / Warehouses** | Full-partition 4-tier reconciliation, WAP staging gates | `data` |
| **AI / Prompts / Agents** | Golden evals, adversarial injection containment, Rogan-Gladen, `pass^k` | `ai-engineering` |
