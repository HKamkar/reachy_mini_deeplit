// Measures the web app (static/deeplit_robotics/) the way a phone meets the robot: plain http, no service worker,
// CPU slowed 4x, a cold first visit and a repeat visit, per page. Also the CPU Talk uses while someone speaks
// (conversation.level 15 times a second). See static/deeplit_robotics/GUIDE.md, "Measure".
//
//   node scripts/ui_perf.cjs                      # every page, against http://localhost:7860
//   node scripts/ui_perf.cjs "#/,#/settings"      # some pages
//   UI_URL=http://reachy-mini.local:7860 node scripts/ui_perf.cjs
//
// Needs playwright-core and its Chromium. On the build VM: PLAYWRIGHT=/home/kamkar/projects/website/node_modules/playwright-core
const { chromium } = require(process.env.PLAYWRIGHT || "playwright-core");

const BASE = (process.env.UI_URL || "http://localhost:7860").replace(/\/$/, "");
const PAGES = (process.argv[2] || "#/,#/personalities,#/memory,#/vision,#/settings,#/accessory,SIGNIN").split(",");
const urlOf = (page) => (page === "SIGNIN" ? `${BASE}/static/deeplit_robotics/sign-in.html` : `${BASE}/${page}`);

async function measurePage(browser, page) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, serviceWorkers: "block" });
  const tab = await context.newPage();
  const cdp = await context.newCDPSession(tab);
  await cdp.send("Network.enable");
  await cdp.send("Performance.enable");
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  const net = { requests: 0, bytes: 0, notModified: 0 };
  cdp.on("Network.responseReceived", (e) => e.response.status === 304 && net.notModified++);
  cdp.on("Network.loadingFinished", (e) => {
    net.requests++;
    net.bytes += e.encodedDataLength;
  });
  await tab.addInitScript(() => {
    window.__lcp = 0;
    window.__tbt = 0;
    new PerformanceObserver((list) => list.getEntries().forEach((e) => (window.__lcp = e.startTime))).observe({ type: "largest-contentful-paint", buffered: true });
    new PerformanceObserver((list) => list.getEntries().forEach((e) => (window.__tbt += Math.max(0, e.duration - 50)))).observe({ type: "longtask", buffered: true });
  });

  await tab.goto(urlOf(page), { waitUntil: "load" });
  await tab.waitForTimeout(4000);
  const paint = await tab.evaluate(() => ({
    fcp: performance.getEntriesByName("first-contentful-paint")[0]?.startTime || 0,
    lcp: window.__lcp,
    tbt: window.__tbt,
    dom: document.getElementsByTagName("*").length,
  }));
  const first = { ...net };

  const metrics = async () => Object.fromEntries((await cdp.send("Performance.getMetrics")).metrics.map((m) => [m.name, m.value]));
  const before = await metrics();
  await tab.waitForTimeout(10000);
  const after = await metrics();

  Object.assign(net, { requests: 0, bytes: 0, notModified: 0 });
  await tab.goto("about:blank");
  await tab.goto(urlOf(page), { waitUntil: "load" });
  await tab.waitForTimeout(3000);

  await context.close();
  return {
    page,
    firstKB: Math.round(first.bytes / 1024),
    requests: first.requests,
    fcpMs: Math.round(paint.fcp),
    lcpMs: Math.round(paint.lcp),
    blockingMs: Math.round(paint.tbt),
    idleCpuPct: +(((after.TaskDuration - before.TaskDuration) / 10) * 100).toFixed(1),
    heapMB: +(after.JSHeapUsedSize / 1048576).toFixed(1),
    dom: paint.dom,
    repeatKB: +(net.bytes / 1024).toFixed(1),
    repeat304: `${net.notModified}/${net.requests}`,
  };
}

async function measureTalking(browser) {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, serviceWorkers: "block" });
  const tab = await context.newPage();
  const cdp = await context.newCDPSession(tab);
  await cdp.send("Performance.enable");
  await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
  await tab.addInitScript(() => {
    const Real = window.WebSocket;
    window.WebSocket = class extends Real {
      constructor(...args) {
        super(...args);
        window.__ws = this;
      }
    };
  });
  await tab.goto(urlOf("#/"));
  await tab.waitForTimeout(3000);
  const metrics = async () => Object.fromEntries((await cdp.send("Performance.getMetrics")).metrics.map((m) => [m.name, m.value]));
  const before = await metrics();
  // 10 s of voice levels: the person for half, the robot for half, as the robot pushes them.
  await tab.evaluate(
    () =>
      new Promise((done) => {
        const presence = document.querySelector(".presence");
        let i = 0;
        const timer = setInterval(() => {
          if (i === 0) presence.dataset.state = "listening";
          if (i === 75) presence.dataset.state = "speaking";
          const params = { role: i < 75 ? "user" : "assistant", rms: 0.3 + 0.3 * Math.sin(i / 3) };
          window.__ws.dispatchEvent(new MessageEvent("message", { data: JSON.stringify({ jsonrpc: "2.0", method: "conversation.level", params }) }));
          if (++i >= 150) {
            clearInterval(timer);
            done();
          }
        }, 1000 / 15);
      })
  );
  const after = await metrics();
  await context.close();
  return {
    talkingCpuPct: +(((after.TaskDuration - before.TaskDuration) / 10) * 100).toFixed(1),
    styleMs: Math.round((after.RecalcStyleDuration - before.RecalcStyleDuration) * 1000),
    layouts: after.LayoutCount - before.LayoutCount,
  };
}

(async () => {
  const browser = await chromium.launch();
  const rows = [];
  for (const page of PAGES) rows.push(await measurePage(browser, page));
  console.table(rows);
  if (PAGES.includes("#/")) console.log("Talk while someone speaks (CPU of one core slowed 4x, 10 s):", await measureTalking(browser));
  await browser.close();
})();
