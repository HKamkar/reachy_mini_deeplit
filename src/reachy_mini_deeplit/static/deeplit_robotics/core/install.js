/**
 * Installing the app: the service worker, and the browser's install offer (where it makes one).
 *
 * Chrome and Edge offer "Install" only on a secure address (https, or localhost) with a service worker; Safari on
 * iPhone and iPad installs from Share > Add to Home Screen on any address. `installState` tells Settings which applies.
 */

import { observable } from "./store.js";

const standalone = () =>
  matchMedia("(display-mode: standalone)").matches || matchMedia("(display-mode: window-controls-overlay)").matches || navigator.standalone === true;

/** "installed" | "ready" (the browser offers it now) | "ios" (Share > Add to Home Screen) | "insecure" | "unsupported" */
export const installState = observable("unsupported");
let deferred = null;

function settle() {
  if (standalone()) installState.set("installed");
  else if (deferred) installState.set("ready");
  else if (/iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1)) installState.set("ios");
  else if (!window.isSecureContext) installState.set("insecure");
  else installState.set("unsupported");
}

export function startInstall() {
  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch((error) => console.warn("Service worker not registered", error));
  }
  window.addEventListener("beforeinstallprompt", (event) => {
    event.preventDefault();
    deferred = event;
    settle();
  });
  window.addEventListener("appinstalled", () => {
    deferred = null;
    settle();
  });
  settle();
}

/** Show the browser's own install dialog; resolves true when the person accepts. */
export async function install() {
  if (!deferred) return false;
  const prompt = deferred;
  deferred = null;
  await prompt.prompt();
  const { outcome } = await prompt.userChoice;
  settle();
  return outcome === "accepted";
}
