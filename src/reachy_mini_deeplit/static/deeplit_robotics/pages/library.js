/**
 * The component library: every shared component and standard layout of the app, drawn live by the same code the
 * pages use (ui/, styles/), in every variant, size and state, in both themes. Open it at
 * /static/deeplit_robotics/library.html (?theme=light|dark). Not in the menu: it is for the people who build pages.
 *
 * When a component or layout is added to ui/, add it here too; a test checks every export of ui/ appears.
 */

import { h } from "../core/dom.js";
import { applyTheme } from "../core/theme.js";
import { ICON_NAMES, icon } from "../core/icons.js";
import { avatarFor } from "../core/format.js";
import { button, field, iconButton, input, segmented, select, textarea, toggle } from "../ui/controls.js";
import {
  actions,
  avatar,
  brandMark,
  chip,
  empty,
  facts,
  grid,
  indexed,
  notice,
  pageHeader,
  row,
  rows,
  section,
  sectionIndex,
  skeleton,
  split,
  stack,
  statusDot,
} from "../ui/layout.js";
import { confirm, openSheet, spinner, toast } from "../ui/overlay.js";

const TONES = ["neutral", "accent", "purple", "success", "warning", "danger"];
const NOTICE_TONES = ["info", "success", "warning", "danger", "busy"];

const COLOURS = [
  ["Ground", ["--bg", "--surface", "--surface-raised", "--surface-sunken", "--field", "--field-hover"]],
  ["Text", ["--text", "--text-body", "--text-muted", "--brand-ink"]],
  ["Lines", ["--border", "--border-strong", "--focus", "--scrollbar"]],
  ["Accent", ["--accent", "--accent-soft", "--accent-line", "--purple", "--purple-text", "--purple-soft"]],
  ["Status", ["--success", "--success-soft", "--warning", "--warning-soft", "--danger", "--danger-soft"]],
];
const TYPE = [
  ["--text-3xl", "Page title", "display"],
  ["--text-2xl", "Large heading", "display"],
  ["--text-xl", "Sheet title", "display"],
  ["--text-lg", "Section title", "display"],
  ["--text-md", "Lead text", "body"],
  ["--text-base", "Body text and controls", "body"],
  ["--text-sm", "Descriptions, hints, labels", "body"],
  ["--text-xs", "Meta and counts", "body"],
];
const SPACE = ["--space-1", "--space-2", "--space-3", "--space-4", "--space-5", "--space-6", "--space-8", "--space-10", "--space-12", "--space-16"];
const RADII = ["--radius-control", "--radius-small", "--radius-card", "--radius-pill"];

const PARTS = [
  ["foundations", "Foundations"],
  ["brand", "Brand"],
  ["icons", "Icons"],
  ["buttons", "Buttons"],
  ["forms", "Form controls"],
  ["status", "Status"],
  ["content", "Content"],
  ["overlays", "Overlays"],
  ["layouts", "Page layouts"],
];

/** One component: its name, how it is called, and its live examples. */
function entry(name, signature, ...demos) {
  return h(
    "div",
    { class: "library__entry" },
    h("div", { class: "library__entry-head" }, h("h3", { class: "library__entry-name" }, name), signature ? h("code", { class: "library__sig" }, signature) : null),
    h("div", { class: "library__demo" }, demos)
  );
}

/** An example with a caption under it. */
function sample(caption, ...content) {
  return h("figure", { class: "library__sample" }, h("div", { class: "library__sample-body" }, content), h("figcaption", { class: "library__caption" }, caption));
}

/** Set something up on an element and return it: a busy button, a field with an error. */
function tap(el, fn) {
  fn(el);
  return el;
}

function tokenValue(name) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

function mount(root) {
  const sections = stack();
  const index = sectionIndex(
    PARTS.map(([id, label]) => ({ id: `library-${id}`, label })),
    { label: "Library sections" }
  );

  /* Theme: this page only, not saved (the app's own choice stays as it is). */
  const themeSwitch = segmented(
    [
      { value: "dark", label: "Dark", icon: "moon" },
      { value: "light", label: "Light", icon: "sun" },
    ],
    {
      label: "Theme",
      value: document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark"),
      onChange: (value) => {
        applyTheme(value);
        refreshValues();
      },
    }
  );

  const topbar = h(
    "header",
    { class: "topbar" },
    h(
      "div",
      { class: "topbar__inner library__topbar" },
      h("span", { class: "brand", role: "img", "aria-label": "deeplit® Robotics component library" }, ...brandMark({ robot: "Component library" })),
      themeSwitch
    )
  );

  const valueEls = [];
  function refreshValues() {
    for (const [el, name] of valueEls) el.textContent = tokenValue(name);
  }
  const valueOf = (name) => {
    const el = h("span", { class: "library__value" });
    valueEls.push([el, name]);
    return el;
  };

  const parts = {
    foundations: section(
      "Foundations",
      { id: "library-foundations", description: "Every colour, size, radius and duration comes from styles/tokens.css. Both themes set the same names." },
      entry(
        "Colour",
        "each name below, used as var()",
        ...COLOURS.map(([group, names]) =>
          h(
            "div",
            { class: "library__swatches" },
            h("p", { class: "library__group" }, group),
            names.map((name) => h("div", { class: "library__swatch" }, h("span", { class: "library__chip", style: { background: `var(${name})` } }), h("code", {}, name), valueOf(name)))
          )
        )
      ),
      entry(
        "Type",
        "Inter Tight (--font-display) from 20 px; DM Sans (--font-body) below; Chivo Mono (.mono) for measurements",
        h(
          "div",
          { class: "library__type" },
          TYPE.map(([name, use, face]) =>
            h(
              "div",
              { class: "library__type-row" },
              h("span", { class: `library__type-sample library__type-sample--${face}`, style: { fontSize: `var(${name})` } }, use),
              h("code", {}, name),
              valueOf(name)
            )
          ),
          h("div", { class: "library__type-row" }, h("span", { class: "mono library__type-sample" }, "1.95 s · 27% · 640 px"), h("code", {}, ".mono"), h("span", { class: "library__value" }, "Chivo Mono"))
        )
      ),
      entry(
        "Spacing",
        "--space-1 to --space-16, used as var()",
        h(
          "div",
          { class: "library__spaces" },
          SPACE.map((name) => h("div", { class: "library__space" }, h("span", { class: "library__space-bar", style: { width: `var(${name})` } }), h("code", {}, name), valueOf(name)))
        )
      ),
      entry(
        "Radius and elevation",
        "--radius-control, -small, -card, -pill; --shadow-raised, --shadow-overlay",
        h(
          "div",
          { class: "library__radii" },
          RADII.map((name) => sample(name, h("span", { class: "library__radius", style: { borderRadius: `var(${name})` } }))),
          sample("--shadow-raised", h("span", { class: "library__radius library__radius--raised" })),
          sample("--shadow-overlay", h("span", { class: "library__radius library__radius--overlay" }))
        )
      )
    ),

    brand: section(
      "Brand",
      { id: "library-brand", description: "The logo follows the theme (--logo). \"Robotics\" beside it takes the wordmark's colour (--brand-ink)." },
      entry(
        "Lockup",
        'h("span", { class: "brand" }, ...brandMark({ robot }))',
        sample(
          "The header (--logo-height, 22 px)",
          h("span", { class: "brand" }, ...brandMark())
        )
      ),
      entry(
        "Logo sizes",
        "background: var(--logo)",
        ...[16, 22.45, 32, 48].map((size) => sample(`${Math.round(size)} px`, h("span", { class: "library__logo", style: { height: `${size}px` } })))
      ),
      entry(
        "Symbol",
        "img/mark.svg: tab and app icons; img/symbol.svg: the star alone",
        ...[16, 32, 64].map((size) => sample(`${size} px`, h("img", { src: "/static/deeplit_robotics/img/mark.svg", width: size, height: size, alt: "" }))),
        sample("Star", h("img", { src: "/static/deeplit_robotics/img/symbol.svg", width: 40, height: 40, alt: "" }))
      )
    ),

    icons: section(
      "Icons",
      { id: "library-icons", description: "One set, 24 grid, 1.6 stroke, in core/icons.js. Add a missing one there." },
      entry(
        `${ICON_NAMES.length} icons`,
        'icon(name, { size: 20, label })',
        h(
          "ul",
          { class: "library__icons", role: "list" },
          ICON_NAMES.map((name) => h("li", { class: "library__icon" }, icon(name, { size: 22 }), h("code", {}, name)))
        )
      ),
      entry("Sizes", "size: 16 | 20 | 24", ...[16, 20, 24].map((size) => sample(`${size} px`, icon("vision", { size }))))
    ),

    buttons: section(
      "Buttons",
      { id: "library-buttons", description: "One primary button per screen at most. Busy shows a spinner and keeps the button's width." },
      entry(
        "Variants",
        'button(label, { variant: "primary" | "secondary" | "ghost" | "danger" })',
        ...["primary", "secondary", "ghost", "danger"].map((variant) => sample(variant, button(variant === "danger" ? "Delete" : "Save", { variant })))
      ),
      entry(
        "Sizes and icons",
        'size: "md" | "sm"; icon: name',
        sample("md", button("Add source", { icon: "plus" })),
        sample("sm", button("Start over", { size: "sm", icon: "refresh" })),
        sample("sm ghost", button("Recent turns", { size: "sm", variant: "ghost", icon: "logs" })),
        sample("primary with icon", button("Create and use", { variant: "primary", icon: "check" }))
      ),
      entry(
        "States",
        ".setBusy(true, label); disabled",
        sample("busy", tap(button("Save", { variant: "primary" }), (b) => b.setBusy(true, "Saving"))),
        sample("disabled", button("Save", { variant: "primary", disabled: true })),
        sample("disabled secondary", button("Apply", { disabled: true }))
      ),
      entry(
        "Icon buttons",
        'iconButton(icon, label, { variant: "ring" | "ghost", pressed })',
        sample("ring", iconButton("menu", "Open menu")),
        sample("ghost", iconButton("trash", "Remove", { variant: "ghost" })),
        sample("pressed", iconButton("mic", "Microphone", { pressed: true })),
        sample("not pressed", iconButton("mic", "Microphone", { pressed: false }))
      )
    ),

    forms: section(
      "Form controls",
      { id: "library-forms", description: "Every control sits in a field() with its label; hints say what to type, errors what to fix." },
      h(
        "div",
        { class: "library__form-grid" },
        field("Address", input({ placeholder: "https://…" }), { hint: "Starts with https://." }),
        field("Host or IP address", input({ value: "reachy-mini.local" })),
        tap(field("API key", input({ type: "password", value: "short" })), (f) => f.setError("That key is too short. Paste the whole key.")),
        field("Disabled", tap(input({ value: "Locked on this robot" }), (control) => (control.disabled = true))),
        field("Voice", select(["Aiden", "Ava", "Andrew"], { value: "Aiden" }), { hint: "select(options, { value })" }),
        field("Instructions", textarea({ rows: 3, placeholder: "Who it is and how it talks." }))
      ),
      entry(
        "Switches",
        "toggle(title, { description, checked, onChange, disabled })",
        h(
          "div",
          { class: "library__toggles" },
          toggle("Use the camera", { description: "Lets Reachy Mini look when a personality asks.", checked: true }),
          toggle("See the room", { description: "Off: the camera is used only for a photo." }),
          toggle("Locked", { description: "disabled", checked: true, disabled: true })
        )
      ),
      entry(
        "Segmented choice",
        "segmented([{ value, label, icon }], { value, onChange, label })",
        sample("2-5 options", segmented([{ value: "device", label: "Device", icon: "monitor" }, { value: "dark", label: "Dark", icon: "moon" }, { value: "light", label: "Light", icon: "sun" }], { value: "device", label: "Theme" })),
        sample("text only", segmented([{ value: "1", label: "When sure" }, { value: "2", label: "Every sentence" }], { value: "1", label: "Gestures" }))
      )
    ),

    status: section(
      "Status",
      { id: "library-status", description: "Chips name a state; notices report what just happened; empty states say what to do next." },
      entry("Chips", 'chip(text, { tone, icon })', ...TONES.map((tone) => sample(tone, chip(tone === "success" ? "Set up" : tone[0].toUpperCase() + tone.slice(1), { tone, icon: tone === "success" ? "check" : undefined })))),
      entry("Status dots", "statusDot(text, tone)", ...["success", "warning", "danger", "neutral"].map((tone) => sample(tone, statusDot({ success: "Online", warning: "Connecting", danger: "Offline", neutral: "Idle" }[tone], tone)))),
      entry(
        "Notices",
        "notice(text, tone) with .show(text, tone) and .clear()",
        stack(
          ...NOTICE_TONES.map((tone) =>
            notice(
              {
                info: "Changes apply the next time this personality is chosen.",
                success: "Connected. The services answer with this address and key.",
                warning: "Add the services address and API key first.",
                danger: "Could not save: the robot did not answer. Try again.",
                busy: "Checking pollen-robotics/reachy-mini-weather-tool.",
              }[tone],
              tone
            )
          )
        )
      ),
      entry("Loading", "skeleton(lines), spinner(label)", h("div", { class: "library__wide library__skeleton" }, skeleton(3)), sample("spinner", spinner("Loading"))),
      entry(
        "Empty state",
        "empty({ icon, title, text, action })",
        h("div", { class: "library__wide" }, empty({ icon: "box", title: "No tool sources yet", text: "Add a Hugging Face Space or your own MCP server to give Reachy Mini new tools.", action: button("Add source", { icon: "plus" }) }))
      )
    ),

    content: section(
      "Content",
      { id: "library-content", description: "Rows for lists (put them in a section with flush: true), facts for label and value pairs." },
      entry(
        "Rows",
        "rows(row({ lead, title, meta, trailing, href | onClick, current }))",
        h(
          "div",
          { class: "library__wide library__framed" },
          rows(
            row({ lead: "vision", title: "Seeing", meta: "Camera and live vision are set on the Vision page", href: "#", trailing: [chip("On", { tone: "accent" }), icon("chevron-right", { size: 18 })] }),
            row({ lead: "box", title: "Reachy Mini Weather Tool", meta: "1 tool · Hugging Face Space", trailing: iconButton("trash", "Remove", { variant: "ghost", size: 18 }) }),
            row({ lead: "personalities", title: "Default", meta: "Talking now", current: true, onClick: () => {} }),
            row({ lead: "info", title: "A static row", meta: "No target: nothing to press" })
          )
        )
      ),
      entry("Facts", "facts([[label, value]])", h("div", { class: "library__wide" }, facts([["Version", h("span", { class: "mono" }, "1.8.0")], ["Connection", "Pollen's servers"], ["Camera", "On"], ["CPU", h("span", { class: "mono" }, "27%")]]))),
      entry("Avatars", "avatar(src, { size })", ...[24, 32, 44, 64, 96].map((size) => sample(`${size} px`, avatar(avatarFor("default"), { size })))),
      entry("Actions row", "actions(...buttons)", h("div", { class: "library__wide" }, actions(button("Save", { variant: "primary" }), button("Check connection", { variant: "ghost", icon: "refresh" }))))
    ),

    overlays: section(
      "Overlays",
      { id: "library-overlays", description: "Sheets for a task that needs room; confirm before what cannot be undone; toasts for done." },
      entry(
        "Sheets",
        'openSheet({ title, description, content, footer, size: "md" | "lg" })',
        sample("md", button("Open sheet", { onClick: () => demoSheet("md") })),
        sample("lg", button("Open large sheet", { onClick: () => demoSheet("lg") }))
      ),
      entry(
        "Confirm",
        "confirm({ title, message, confirmLabel, danger }) resolves true or false",
        sample("plain", button("Restore defaults", { icon: "refresh", onClick: () => confirm({ title: "Restore the default tools?", message: "Default goes back to the tools it came with.", confirmLabel: "Restore defaults" }) })),
        sample("danger", button("Remove source", { variant: "danger", onClick: () => confirm({ title: "Remove the weather tool?", message: "Its tools are switched off for every personality.", confirmLabel: "Remove source", danger: true }) }))
      ),
      entry(
        "Toasts",
        'toast(message, { tone: "info" | "success" | "danger" })',
        ...["info", "success", "danger"].map((tone) => sample(tone, button(`Show ${tone}`, { size: "sm", onClick: () => toast({ info: "Voice applied until the personality changes.", success: "Tools saved.", danger: "Could not reach the robot." }[tone], { tone }) })))
      )
    ),

    layouts: section(
      "Page layouts",
      { id: "library-layouts", description: "Every page body is one of these. They stack into one column on a phone." },
      entry(
        "Page header",
        "pageHeader(title, { lede, actions })",
        h("div", { class: "library__wide library__framed library__pad" }, pageHeader("Personalities", { lede: "How Reachy Mini talks, what it knows and what it may do.", actions: button("New personality", { icon: "plus" }) }))
      ),
      entry("Stack", "stack(...sections): Talk's log, Memory, any plain page", h("div", { class: "library__wide" }, stack(demoSection("First section", 2), demoSection("Second section", 3)))),
      entry("Grid", "grid(...sections): cards side by side, Personalities", h("div", { class: "library__wide" }, grid(demoSection("Card", 2), demoSection("Card", 2), demoSection("Card", 2)))),
      entry(
        "Split",
        "split({ side, main }): controls beside what they control, Vision",
        h("div", { class: "library__wide" }, split({ side: [demoSection("Controls", 2), demoSection("More controls", 2)], main: [demoSection("The live view", 6)] }))
      ),
      entry(
        "Indexed",
        "indexed(sectionIndex(entries, { target }), stack(...sections)): a long page, Settings",
        h(
          "div",
          { class: "library__wide" },
          indexed(
            sectionIndex([{ id: "a", label: "Connection" }, { id: "b", label: "Speech" }, { id: "c", label: "About" }], { label: "Example index" }),
            stack(demoSection("Connection", 2), demoSection("Speech", 3))
          )
        )
      )
    ),
  };

  sections.append(...PARTS.map(([id]) => parts[id]));

  root.append(
    topbar,
    h(
      "main",
      { class: "main page library" },
      pageHeader("Component library", {
        lede: "Every shared component and page layout of the app, drawn by the code the pages use. Switch the theme above to check both.",
      }),
      indexed(index, sections)
    )
  );
  refreshValues();
  index.refresh();
}

function demoSection(title, lines) {
  return section(title, { description: "A section of this layout." }, skeleton(lines));
}

function demoSheet(size) {
  const name = field("Name", input({ placeholder: "zen_master" }), { hint: "Letters, numbers, dashes and underscores." });
  const text = field("Instructions", textarea({ rows: size === "lg" ? 10 : 5, placeholder: "Who it is and how it talks." }));
  const sheet = openSheet({
    title: size === "lg" ? "A large sheet" : "New personality",
    description: "Its body scrolls; the shade at an edge shows there is more.",
    size,
    content: stack(name, text, skeleton(6)),
    footer: [button("Cancel", { variant: "ghost", onClick: () => sheet.close() }), button("Create and use", { variant: "primary", icon: "check", onClick: () => sheet.close() })],
  });
}

mount(document.getElementById("library"));
