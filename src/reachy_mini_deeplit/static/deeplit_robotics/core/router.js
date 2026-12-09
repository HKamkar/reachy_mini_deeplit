/**
 * Hash router with lazily loaded pages: a page's code and stylesheet load the first time it is opened, so the robot
 * serves only what is used. Routes keep Pollen's addresses (#/, #/personalities, ...), so old links still work.
 */

import { observable } from "./store.js";

/** The current route name, e.g. "talk". */
export const currentRoute = observable(null);

/**
 * @param {Array<{name: string, path: string, load: () => Promise<{mount: Function}>}>} routes
 * @param {{outlet: HTMLElement, fallback: string, onError: (error: unknown, outlet: HTMLElement) => void,
 *   redirects?: Record<string, (params: URLSearchParams) => string>}} options  old address -> its new one
 */
export function createRouter(routes, { outlet, fallback, onError, redirects = {} }) {
  const byPath = new Map(routes.map((route) => [route.path, route]));
  let controller = null;
  let token = 0;

  function parse() {
    let [path, query = ""] = (location.hash || "#/").split("?");
    const moved = redirects[path];
    if (moved) {
      history.replaceState(null, "", moved(new URLSearchParams(query)));
      [path, query = ""] = location.hash.split("?");
    }
    return { route: byPath.get(path) || byPath.get(fallback), params: new URLSearchParams(query) };
  }

  async function render() {
    const { route, params } = parse();
    token += 1;
    const mine = token;
    controller?.abort();
    controller = new AbortController();
    const { signal } = controller;
    currentRoute.set(route.name);
    outlet.setAttribute("aria-busy", "true");
    try {
      const page = await route.load();
      if (mine !== token) return;
      const view = document.createElement("div");
      view.className = `page page--${route.name}`;
      await page.mount({ root: view, signal, params, navigate });
      if (mine !== token) return;
      outlet.replaceChildren(view);
      window.scrollTo({ top: 0 });
    } catch (error) {
      if (mine !== token || signal.aborted) return;
      console.error(`Page ${route.name} failed`, error);
      onError(error, outlet);
    } finally {
      if (mine === token) outlet.removeAttribute("aria-busy");
    }
  }

  function navigate(path) {
    if (location.hash === path) render();
    else location.hash = path;
  }

  window.addEventListener("hashchange", render);
  return { start: render, navigate };
}
