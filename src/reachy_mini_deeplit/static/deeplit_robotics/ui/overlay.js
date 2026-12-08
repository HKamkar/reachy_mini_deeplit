/**
 * Overlays: the sheet (a native <dialog>: bottom sheet on a phone, centred panel on wider screens), confirm(), and
 * toasts. Native <dialog> gives focus trapping, Escape and the top layer for free.
 */

import { h } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { button, iconButton } from "./controls.js";

/**
 * Open a sheet. Returns { el, close(result), closed: Promise<result> }. `content` and `footer` are elements;
 * `size`: "md" | "lg". Closing by Escape, the X or the backdrop resolves `closed` with undefined.
 */
export function openSheet({ title, description, content, footer, size = "md", signal } = {}) {
  const titleId = `sheet-${Math.random().toString(36).slice(2, 8)}`;
  let result;
  const dialog = h(
    "dialog",
    { class: ["sheet", `sheet--${size}`], "aria-labelledby": titleId },
    h(
      "div",
      { class: "sheet__panel" },
      h(
        "header",
        { class: "sheet__head" },
        h("div", {}, h("h2", { class: "sheet__title", id: titleId }, title), description ? h("p", { class: "sheet__desc" }, description) : null),
        iconButton("x", "Close", { variant: "ghost", onClick: () => close() })
      ),
      h("div", { class: "sheet__body" }, content),
      footer ? h("footer", { class: "sheet__foot" }, footer) : null
    )
  );
  const closed = new Promise((resolve) => {
    dialog.addEventListener(
      "close",
      () => {
        resolve(result);
        dialog.remove();
      },
      { once: true }
    );
  });
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) close();
  });
  function close(value) {
    result = value;
    if (!dialog.open) return;
    dialog.classList.add("is-closing");
    const finish = () => dialog.close();
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) finish();
    else setTimeout(finish, 160);
  }
  signal?.addEventListener("abort", () => close(), { once: true });
  document.body.append(dialog);
  dialog.showModal();
  return { el: dialog, close, closed };
}

/** Ask before something that cannot be undone. Resolves true when confirmed. */
export function confirm({ title, message, confirmLabel = "Confirm", danger = false, signal } = {}) {
  const yes = button(confirmLabel, { variant: danger ? "danger" : "primary", onClick: () => sheet.close(true) });
  const no = button("Cancel", { variant: "ghost", onClick: () => sheet.close(false) });
  const sheet = openSheet({
    title,
    content: message ? h("p", { class: "sheet__message" }, message) : null,
    footer: [no, yes],
    signal,
  });
  queueMicrotask(() => no.focus());
  return sheet.closed.then(Boolean);
}

let region = null;

/** A short message at the bottom of the screen. tone: "info" | "success" | "danger". */
export function toast(message, { tone = "info", icon: iconName, timeout = 3200 } = {}) {
  if (!region) {
    region = h("div", { class: "toasts", role: "status", "aria-live": "polite" });
    document.body.append(region);
  }
  const ICONS = { info: "info", success: "check", danger: "alert" };
  const el = h("div", { class: ["toast", `toast--${tone}`] }, icon(iconName || ICONS[tone] || "info", { size: 18 }), h("span", {}, message));
  region.append(el);
  setTimeout(() => {
    el.classList.add("is-leaving");
    setTimeout(() => el.remove(), 220);
  }, timeout);
}

/** A placement-free spinner element, for inline waits. */
export function spinner(label = "Loading") {
  return h("span", { class: "spinner", role: "img", "aria-label": label });
}

export { icon };
