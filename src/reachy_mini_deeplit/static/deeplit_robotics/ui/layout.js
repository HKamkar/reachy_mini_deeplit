/**
 * Layout pieces: the page header, sections, rows, key-value lists, notices, chips, empty states and skeletons.
 * Pages compose these; no page invents its own container.
 */

import { h } from "../core/dom.js";
import { icon } from "../core/icons.js";

/** A page's title block: h1, a one-line lede, and optional actions on the right. */
export function pageHeader(title, { lede, actions } = {}) {
  return h(
    "header",
    { class: "page-header" },
    h("div", { class: "page-header__text" }, h("h1", {}, title), lede ? h("p", { class: "page-header__lede" }, lede) : null),
    actions ? h("div", { class: "page-header__actions" }, actions) : null
  );
}

/** A section: a titled panel. `actions` sit by the title; `flush` lets rows run edge to edge. */
export function section(title, { description, actions, flush = false, id, tone } = {}, ...children) {
  return h(
    "section",
    { class: ["section", flush && "section--flush", tone && `section--${tone}`], id, "aria-labelledby": id ? `${id}-title` : null },
    title || actions
      ? h(
          "div",
          { class: "section__head" },
          h(
            "div",
            { class: "section__titles" },
            title ? h("h2", { class: "section__title", id: id ? `${id}-title` : null }, title) : null,
            description ? h("p", { class: "section__desc" }, description) : null
          ),
          actions ? h("div", { class: "section__actions" }, actions) : null
        )
      : null,
    h("div", { class: "section__body" }, children)
  );
}

/** A list of rows inside a section. */
export function rows(...items) {
  return h("ul", { class: "rows", role: "list" }, items);
}

/**
 * One row: leading visual (icon name or element), title, meta line, trailing content (buttons, chips, chevron).
 * With `onClick` (or `href`) the whole row is the target.
 */
export function row({ lead, title, meta, trailing, onClick, href, current, label } = {}) {
  const leadEl = typeof lead === "string" ? h("span", { class: "row__icon" }, icon(lead, { size: 20 })) : lead || null;
  const body = [
    leadEl,
    h("span", { class: "row__text" }, h("span", { class: "row__title" }, title), meta ? h("span", { class: "row__meta" }, meta) : null),
    trailing ? h("span", { class: "row__trailing" }, trailing) : null,
  ];
  const inner = href
    ? h("a", { class: "row__target", href, "aria-current": current ? "true" : null, "aria-label": label }, body)
    : onClick
      ? h("button", { type: "button", class: "row__target", onClick, "aria-current": current ? "true" : null, "aria-label": label }, body)
      : h("div", { class: "row__target row__target--static" }, body);
  return h("li", { class: ["row", current && "is-current"] }, inner);
}

/** Facts as a definition list: [[label, value], ...]; values may be elements. */
export function facts(pairs) {
  return h(
    "dl",
    { class: "facts" },
    pairs.filter(Boolean).map(([label, value]) => h("div", { class: "facts__item" }, h("dt", {}, label), h("dd", {}, value)))
  );
}

/**
 * An inline status line under a form or action. tone: "info" | "success" | "warning" | "danger" | "busy".
 * Returns the element with .show(message, tone) and .clear().
 */
export function notice(message = "", tone = "info") {
  const el = h("p", { class: "notice", role: "status", "aria-live": "polite", hidden: !message });
  const ICONS = { info: "info", success: "check", warning: "alert", danger: "alert" };
  el.show = (text, nextTone = "info") => {
    el.className = `notice notice--${nextTone}`;
    el.replaceChildren(
      nextTone === "busy" ? h("span", { class: "spinner", "aria-hidden": "true" }) : icon(ICONS[nextTone] || "info", { size: 16 }),
      h("span", {}, text)
    );
    el.hidden = !text;
  };
  el.clear = () => {
    el.hidden = true;
    el.replaceChildren();
  };
  if (message) el.show(message, tone);
  return el;
}

/** A small pill label. tone: "neutral" | "accent" | "purple" | "success" | "warning" | "danger". */
export function chip(text, { tone = "neutral", icon: iconName, title } = {}) {
  return h("span", { class: ["chip", `chip--${tone}`], title }, iconName ? icon(iconName, { size: 14 }) : null, text);
}

/** A live dot with a word: online, offline... tone like chip. */
export function statusDot(text, tone = "neutral") {
  return h("span", { class: ["status-dot", `status-dot--${tone}`] }, h("span", { class: "status-dot__dot", "aria-hidden": "true" }), text);
}

/** An empty state that says what to do next. */
export function empty({ icon: iconName = "info", title, text, action } = {}) {
  return h(
    "div",
    { class: "empty" },
    h("span", { class: "empty__icon" }, icon(iconName, { size: 22 })),
    h("p", { class: "empty__title" }, title),
    text ? h("p", { class: "empty__text" }, text) : null,
    action ? h("div", { class: "empty__action" }, action) : null
  );
}

/** Loading placeholder lines, shaped like the content they stand for. */
export function skeleton(lines = 3) {
  return h(
    "div",
    { class: "skeleton", "aria-hidden": "true" },
    Array.from({ length: lines }, (_, index) => h("span", { class: "skeleton__line", style: { "--w": `${92 - index * 17}%` } }))
  );
}

/** A round avatar from an image URL. */
export function avatar(src, { size = 40, alt = "" } = {}) {
  return h(
    "span",
    { class: "avatar", style: { "--size": `${size}px` } },
    h("img", { src, alt, width: size, height: size, loading: "lazy", decoding: "async", draggable: "false" })
  );
}

/** Two or more columns that stack on a phone. */
export function grid(...children) {
  return h("div", { class: "grid" }, children);
}

/** Form actions row: buttons and a notice. */
export function actions(...children) {
  return h("div", { class: "actions" }, children);
}
