/**
 * The app shell: header (deeplit® logo + Robotics, "Reachy Mini" beneath), the one menu, and the connection banner.
 * The menu is built from MENU alone, so every page shows the same items in the same order: a pill navigation from
 * 992 px, a menu button with a full-screen sheet below that.
 */

import { WIDE_SCREEN, h } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { connection } from "../core/rpc.js";
import { currentRoute } from "../core/router.js";
import { accessory } from "../core/robot.js";
import { segmented } from "./controls.js";
import { brandMark } from "./layout.js";
import { setTheme, themeChoice } from "../core/theme.js";

/** The menu: every page, in order. `when` hides an item until the robot has what it needs. */
export const MENU = Object.freeze([
  { name: "talk", path: "#/", label: "Talk", icon: "talk", hint: "Talk to the robot and follow the conversation" },
  { name: "personalities", path: "#/personalities", label: "Personalities", icon: "personalities", hint: "Who the robot is, its voice and language" },
  { name: "memory", path: "#/memory", label: "Memory", icon: "memory", hint: "What each personality remembers" },
  { name: "vision", path: "#/vision", label: "Vision", icon: "vision", hint: "Camera, live vision and who can see" },
  { name: "settings", path: "#/settings", label: "Settings", icon: "settings", hint: "Connection, voices, speech, movement, services" },
  {
    name: "accessory",
    path: "#/accessory",
    label: "Accessory",
    icon: "accessory",
    hint: "Personalities on NFC accessories",
    when: () => accessory.get().state !== "unavailable",
  },
]);

export function mountShell(root) {
  const nav = h("nav", { class: "nav", "aria-label": "Main" });
  const navList = h("ul", { class: "nav__list", role: "list" });
  nav.append(navList);

  const menuButton = h(
    "button",
    { type: "button", class: "icon-btn menu-button", "aria-label": "Open menu", "aria-haspopup": "dialog", "aria-expanded": "false" },
    icon("menu", { size: 20 })
  );
  const status = h("span", { class: "conn", role: "status", "aria-live": "polite" }, h("span", { class: "conn__dot", "aria-hidden": "true" }), h("span", { class: "conn__text" }));

  const header = h(
    "header",
    { class: "topbar" },
    h(
      "div",
      { class: "topbar__inner" },
      h(
        "a",
        { class: "brand", href: "#/", "aria-label": "deeplit® Robotics, Reachy Mini: Talk" },
        ...brandMark()
      ),
      nav,
      h("div", { class: "topbar__end" }, status, menuButton)
    )
  );

  const banner = h("div", { class: "banner", role: "alert", hidden: true });
  const main = h("main", { id: "main", class: "main", tabindex: "-1" });
  const skip = h("a", { class: "skip-link", href: "#main", onClick: (e) => { e.preventDefault(); main.focus(); } }, "Skip to content");

  root.replaceChildren(skip, header, banner, main);

  function items() {
    return MENU.filter((item) => !item.when || item.when());
  }

  function renderNav() {
    const route = currentRoute.get();
    navList.replaceChildren(
      ...items().map((item) =>
        h(
          "li",
          {},
          h(
            "a",
            { class: "nav__link", href: item.path, title: item.label, "aria-current": item.name === route ? "page" : null },
            icon(item.icon, { size: 18 }),
            h("span", {}, item.label)
          )
        )
      )
    );
  }

  let sheet = null;
  // Opened from the keyboard (a click with no pointer), focus goes to the current page's row, ring and all; opened by
  // touch or mouse, to the sheet itself, so Safari draws no ring nobody asked for.
  function openMenu(event) {
    const route = currentRoute.get();
    const list = h(
      "ul",
      { class: "menu-sheet__list", role: "list" },
      items().map((item, index) =>
        h(
          "li",
          { style: { "--i": index } },
          h(
            "a",
            {
              class: "menu-sheet__link",
              href: item.path,
              "aria-current": item.name === route ? "page" : null,
              onClick: () => closeMenu(),
            },
            h("span", { class: "menu-sheet__icon" }, icon(item.icon, { size: 22 })),
            h("span", { class: "menu-sheet__text" }, h("span", { class: "menu-sheet__label" }, item.label), h("span", { class: "menu-sheet__hint" }, item.hint)),
            icon("chevron-right", { size: 18, className: "menu-sheet__chevron" })
          )
        )
      )
    );
    const theme = segmented(
      [
        { value: "system", label: "Auto", icon: "monitor" },
        { value: "dark", label: "Dark", icon: "moon" },
        { value: "light", label: "Light", icon: "sun" },
      ],
      { value: themeChoice.get(), label: "Theme", onChange: setTheme }
    );
    sheet = h(
      "dialog",
      { class: "menu-sheet", "aria-label": "Menu", tabindex: "-1" },
      h(
        "div",
        { class: "menu-sheet__panel" },
        h(
          "div",
          { class: "menu-sheet__head" },
          // The header's mark, in the same place, so the menu covers it exactly.
          h("span", { class: "brand", "aria-hidden": "true" }, ...brandMark()),
          h("button", { type: "button", class: "icon-btn", "aria-label": "Close menu", onClick: () => closeMenu() }, icon("x", { size: 20 }))
        ),
        h("nav", { "aria-label": "Main" }, list),
        h("div", { class: "menu-sheet__foot" }, h("span", { class: "menu-sheet__foot-label" }, "Theme"), theme)
      )
    );
    sheet.addEventListener("close", () => {
      sheet?.remove();
      sheet = null;
      menuButton.setAttribute("aria-expanded", "false");
      menuButton.focus();
    });
    document.body.append(sheet);
    sheet.showModal();
    menuButton.setAttribute("aria-expanded", "true");
    if (event?.detail === 0) sheet.querySelector('[aria-current="page"]')?.focus();
    else sheet.focus();
  }
  function closeMenu() {
    if (!sheet) return;
    sheet.classList.add("is-closing");
    const done = () => sheet?.close();
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) done();
    else setTimeout(done, 180);
  }
  menuButton.addEventListener("click", openMenu);
  // Leaving the phone layout with the menu open: close it.
  matchMedia(WIDE_SCREEN).addEventListener("change", (event) => event.matches && sheet?.close());

  currentRoute.watch(renderNav);
  accessory.watch(renderNav);

  // The banner waits a moment: a page that connects within a second never flashes it.
  let bannerTimer = 0;
  connection.watch((state) => {
    status.dataset.state = state;
    status.querySelector(".conn__text").textContent = { online: "Online", connecting: "Connecting", offline: "Reconnecting" }[state];
    document.documentElement.dataset.connection = state;
    clearTimeout(bannerTimer);
    if (state === "online") banner.hidden = true;
    else bannerTimer = setTimeout(() => (banner.hidden = false), 1200);
    banner.replaceChildren(
      h("span", { class: "spinner", "aria-hidden": "true" }),
      h(
        "span",
        {},
        state === "connecting"
          ? "Connecting to the robot. If this takes long, check that the app is running on it."
          : "Lost the robot. Reconnecting; nothing you saved is lost."
      )
    );
  });

  return { main };
}
