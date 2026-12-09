/** The one way the app makes DOM: h() for elements, plus a few small helpers. */

const SVG_NS = "http://www.w3.org/2000/svg";

/**
 * Make an element. `attrs`: class (string or array, falsy entries dropped), style (object), dataset (object),
 * on<Event> (function), html (trusted markup only: our own SVG), any other attribute; null/false skip it.
 */
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  setAttrs(el, attrs);
  append(el, children);
  return el;
}

/** An SVG element (namespace-correct), same attrs as h(). */
export function s(tag, attrs = {}, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  setAttrs(el, attrs);
  append(el, children);
  return el;
}

function setAttrs(el, attrs) {
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value == null || value === false) continue;
    if (key === "class") {
      const name = Array.isArray(value) ? value.filter(Boolean).join(" ") : String(value);
      if (name) el.setAttribute("class", name);
    } else if (key === "style" && typeof value === "object") {
      for (const [prop, v] of Object.entries(value)) {
        if (v == null) continue;
        if (prop.startsWith("--")) el.style.setProperty(prop, String(v));
        else el.style[prop] = v;
      }
    } else if (key === "dataset" && typeof value === "object") {
      for (const [dk, dv] of Object.entries(value)) if (dv != null) el.dataset[dk] = String(dv);
    } else if (key.startsWith("on") && typeof value === "function") {
      el.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === "html") {
      el.innerHTML = String(value);
    } else if (value === true) {
      el.setAttribute(key, "");
    } else {
      el.setAttribute(key, String(value));
    }
  }
}

/** Append children: nodes, strings, numbers, nested arrays; null/false/true skipped. */
export function append(parent, children) {
  for (const child of [children].flat(Infinity)) {
    if (child == null || child === false || child === true) continue;
    parent.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return parent;
}

/** Replace an element's children. */
export function replace(parent, ...children) {
  parent.replaceChildren();
  return append(parent, children);
}

/** Add a listener removed when `signal` aborts. */
export function on(target, type, listener, signal, options = {}) {
  target.addEventListener(type, listener, { ...options, signal });
}

/** Load a page's stylesheet once; resolves when it applies, so the page never shows unstyled. */
const styles = new Map();
export function useStyle(href) {
  if (!styles.has(href)) {
    styles.set(
      href,
      new Promise((resolve) => {
        const link = h("link", { rel: "stylesheet", href });
        link.addEventListener("load", resolve, { once: true });
        link.addEventListener("error", resolve, { once: true });
        document.head.append(link);
      })
    );
  }
  return styles.get(href);
}

/** A stable unique id for label/aria wiring. */
let counter = 0;
export function uid(prefix = "ui") {
  counter += 1;
  return `${prefix}-${counter}`;
}

/** The one breakpoint where the layout changes (menu becomes a bar, columns appear); CSS media queries repeat 992px. */
export const WIDE_SCREEN = "(min-width: 992px)";

/** Scroll an element into view, smoothly unless the person asked for less motion. */
export function scrollToEl(el, block = "start") {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  el.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block });
}
