/**
 * deeplit® Robotics app's service worker, served at /sw.js (deeplit_robotics/app_routes.py fills in the version).
 *
 * The app shell (page, styles, modules, fonts, images) is cached per version, so the app opens at once and still
 * opens when the robot is briefly away. The robot's live data (/rpc, logs) is never cached. Browsers run service
 * workers only on secure addresses (https, or localhost), so on plain http://reachy-mini.local this file is unused.
 */

const VERSION = "__APP_VERSION__";
const CACHE = `deeplit-robotics-${VERSION}`;
const APP = "/static/deeplit_robotics/";
const SHELL = [
  "/",
  `${APP}app.js`,
  `${APP}manifest.webmanifest`,
  `${APP}styles/tokens.css`,
  `${APP}styles/base.css`,
  `${APP}styles/components.css`,
  `${APP}styles/shell.css`,
  `${APP}styles/pages/talk.css`,
  `${APP}core/dom.js`,
  `${APP}core/icons.js`,
  `${APP}core/rpc.js`,
  `${APP}core/router.js`,
  `${APP}core/store.js`,
  `${APP}core/robot.js`,
  `${APP}core/theme.js`,
  `${APP}core/format.js`,
  `${APP}ui/controls.js`,
  `${APP}ui/layout.js`,
  `${APP}ui/overlay.js`,
  `${APP}ui/shell.js`,
  `${APP}pages/talk.js`,
  `${APP}fonts/inter-tight-latin.woff2`,
  `${APP}fonts/dm-sans-latin.woff2`,
  `${APP}fonts/chivo-mono-400-latin.woff2`,
  `${APP}img/logo-on-dark.svg`,
  `${APP}img/logo-on-light.svg`,
  `${APP}img/symbol.svg`,
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((key) => key.startsWith("deeplit-robotics-") && key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== location.origin) return;

  // The page itself: the robot's fresh copy first, the cached one when the robot does not answer within 3 s.
  if (request.mode === "navigate") {
    event.respondWith(fromNetwork(request, 3000).catch(() => caches.match("/", { ignoreSearch: true })));
    return;
  }

  // The app's own files: answer from the cache at once, refresh it behind the scenes.
  if (url.pathname.startsWith(APP)) {
    event.respondWith(
      caches.open(CACHE).then(async (cache) => {
        const cached = await cache.match(request);
        const fresh = fetch(request)
          .then((response) => {
            if (response.ok) cache.put(request, response.clone());
            return response;
          })
          .catch(() => cached);
        return cached || fresh;
      })
    );
  }
  // Everything else (the robot's data, logs, other apps) goes to the robot untouched.
});

function fromNetwork(request, timeoutMs) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("timeout")), timeoutMs);
    fetch(request).then(
      (response) => {
        clearTimeout(timer);
        if (response.ok) caches.open(CACHE).then((cache) => cache.put("/", response.clone()));
        resolve(response);
      },
      (error) => {
        clearTimeout(timer);
        reject(error);
      }
    );
  });
}
