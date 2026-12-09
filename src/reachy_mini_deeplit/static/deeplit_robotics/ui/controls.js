/**
 * Controls: buttons, fields, switches, segmented choices. Every page builds its forms from these, so a control looks
 * and behaves the same everywhere. Each returns a plain element (plus small methods where state changes).
 */

import { h, uid } from "../core/dom.js";
import { icon } from "../core/icons.js";

/**
 * A button. variant: "primary" (one per screen), "secondary", "ghost", "danger". size: "md" | "sm".
 * Returns the <button> with setBusy(busy, label?) for actions that wait on the robot.
 */
export function button(label, { variant = "secondary", size = "md", icon: iconName, onClick, type = "button", title, disabled } = {}) {
  const text = h("span", { class: "btn__label" }, label);
  const lead = iconName ? icon(iconName, { size: size === "sm" ? 16 : 18 }) : null;
  const el = h(
    "button",
    { type, class: ["btn", `btn--${variant}`, size === "sm" && "btn--sm"], title, disabled, onClick },
    lead,
    text
  );
  el.setBusy = (busy, busyLabel) => {
    el.disabled = busy;
    el.toggleAttribute("aria-busy", busy);
    el.classList.toggle("is-busy", busy);
    text.textContent = busy && busyLabel ? busyLabel : label;
  };
  el.setLabel = (next) => {
    label = next;
    text.textContent = next;
  };
  return el;
}

/** A round icon-only button; `label` is its accessible name and tooltip. */
export function iconButton(name, label, { onClick, pressed, variant = "ring", size = 20, attrs = {} } = {}) {
  return h(
    "button",
    {
      type: "button",
      class: ["icon-btn", `icon-btn--${variant}`],
      "aria-label": label,
      title: label,
      "aria-pressed": pressed == null ? null : String(pressed),
      onClick,
      ...attrs,
    },
    icon(name, { size })
  );
}

/**
 * A labelled field around any control: label, the control, then a hint and an error line. `aside`: an element shown
 * beside the control (below it on a narrow screen), e.g. a summary of what the control picked.
 */
export function field(label, control, { hint, aside, id = control.id || uid("field") } = {}) {
  control.id = id;
  const hintEl = hint ? h("p", { class: "field__hint", id: `${id}-hint` }, hint) : null;
  const errorEl = h("p", { class: "field__error", id: `${id}-error`, role: "alert", hidden: true });
  const describedBy = [hintEl && `${id}-hint`, `${id}-error`].filter(Boolean).join(" ");
  control.setAttribute("aria-describedby", describedBy);
  const body = aside ? h("div", { class: "field__row" }, control, aside) : control;
  const el = h("div", { class: "field" }, h("label", { class: "field__label", for: id }, label), body, hintEl, errorEl);
  el.setError = (message) => {
    errorEl.textContent = message || "";
    errorEl.hidden = !message;
    control.toggleAttribute("aria-invalid", Boolean(message));
  };
  return el;
}

/** A single-line input. type: text, url, password, search, number. */
export function input({ type = "text", value = "", placeholder, name, autocomplete = "off", required, inputmode } = {}) {
  const el = h("input", {
    class: "input",
    type,
    name,
    placeholder,
    autocomplete,
    required,
    inputmode,
    spellcheck: type === "text" ? null : "false",
  });
  el.value = value ?? "";
  return el;
}

export function textarea({ value = "", placeholder, rows = 6, name } = {}) {
  const el = h("textarea", { class: "input input--area", rows, placeholder, name });
  el.value = value ?? "";
  return el;
}

/** A select from [{value, label}] (strings work too). */
export function select(options, { value, name } = {}) {
  const el = h(
    "select",
    { class: "input input--select", name },
    options.map((option) => {
      const { value: v, label } = typeof option === "string" ? { value: option, label: option } : option;
      return h("option", { value: v }, label);
    })
  );
  if (value != null) el.value = value;
  const wrap = h("div", { class: "select" }, el, icon("chevron-down", { size: 16, className: "select__chevron" }));
  wrap.control = el;
  return wrap;
}

/**
 * A switch row: title, optional description, and a role=switch button. onChange(checked) may return a promise; the
 * switch waits on it and goes back if it fails. Returns the row with .set(checked), .setDisabled(disabled).
 */
export function toggle(title, { description, checked = false, onChange, disabled } = {}) {
  const id = uid("switch");
  const control = h(
    "button",
    {
      type: "button",
      class: "switch",
      role: "switch",
      id,
      "aria-checked": String(checked),
      "aria-labelledby": `${id}-title`,
      "aria-describedby": description ? `${id}-desc` : null,
      disabled,
    },
    h("span", { class: "switch__thumb", "aria-hidden": "true" })
  );
  const row = h(
    "div",
    { class: "toggle-row" },
    h(
      "div",
      { class: "toggle-row__text" },
      h("span", { class: "toggle-row__title", id: `${id}-title` }, title),
      description ? h("span", { class: "toggle-row__desc", id: `${id}-desc` }, description) : null
    ),
    control
  );
  let value = checked;
  row.set = (next) => {
    value = Boolean(next);
    control.setAttribute("aria-checked", String(value));
  };
  row.setDisabled = (next) => {
    control.disabled = Boolean(next);
  };
  row.setDescription = (text) => {
    const desc = row.querySelector(".toggle-row__desc");
    if (desc) desc.textContent = text;
  };
  row.addEventListener("click", async (event) => {
    if (control.disabled || (event.target.closest("a") && event.target !== control)) return;
    const next = !value;
    row.set(next);
    if (!onChange) return;
    control.disabled = true;
    try {
      await onChange(next);
    } catch {
      row.set(!next);
    } finally {
      control.disabled = false;
    }
  });
  row.control = control;
  return row;
}

/**
 * A segmented choice (radio group) for 2-5 short options [{value, label, icon?}]. onChange(value).
 * Returns the group with .set(value).
 */
export function segmented(options, { value, onChange, label } = {}) {
  const group = h("div", { class: "segmented", role: "radiogroup", "aria-label": label });
  const buttons = options.map((option) =>
    h(
      "button",
      {
        type: "button",
        class: "segmented__option",
        role: "radio",
        "aria-checked": String(option.value === value),
        tabindex: option.value === value ? "0" : "-1",
        dataset: { value: option.value },
        onClick: () => choose(option.value, true),
      },
      option.icon ? icon(option.icon, { size: 16 }) : null,
      h("span", {}, option.label)
    )
  );
  group.append(...buttons);
  group.addEventListener("keydown", (event) => {
    const keys = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 };
    if (!(event.key in keys)) return;
    event.preventDefault();
    const index = buttons.findIndex((b) => b.getAttribute("aria-checked") === "true");
    const next = buttons[(index + keys[event.key] + buttons.length) % buttons.length];
    next.focus();
    choose(next.dataset.value, true);
  });
  function choose(next, user) {
    for (const b of buttons) {
      const on = b.dataset.value === String(next);
      b.setAttribute("aria-checked", String(on));
      b.tabIndex = on ? 0 : -1;
    }
    if (user) onChange?.(next);
  }
  group.set = (next) => choose(next, false);
  return group;
}
