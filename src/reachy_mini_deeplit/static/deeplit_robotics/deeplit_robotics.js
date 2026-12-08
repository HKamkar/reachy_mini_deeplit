/**
 * Deeplit Robotics: the app's own pages and settings, next to Pollen's page.
 * main.js spreads `deeplitRoboticsRoutes` into its routes and calls `installDeeplitRobotics()` once;
 * everything else is added to Pollen's DOM from here, so Pollen's files carry only small hooks.
 */

import { h } from "../js/ui.js";
import { ROUTES } from "./constants.js";
import { addClearButton } from "./conversation.js";
import { mountLiveVisionView } from "./live_vision.js";
import { mountMemoryView } from "./memory.js";
import { addConnectionModes, addServicesSection, addStartupSection } from "./settings.js";
import { mountSpeakersView } from "./speakers.js";

const ICON_ATTRIBUTES =
  'viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" ' +
  'stroke-linejoin="round" aria-hidden="true"';

const HEADER_LINKS = Object.freeze([
  {
    route: ROUTES.MEMORY,
    label: "Memory",
    icon: '<path d="M6 3h11a1 1 0 0 1 1 1v17l-6.5-4L5 21V4a1 1 0 0 1 1-1z"/>',
  },
  {
    route: ROUTES.SPEAKERS,
    label: "Speakers",
    icon:
      '<circle cx="9" cy="8" r="3.2"/><path d="M3.5 20c.6-3.4 2.8-5.5 5.5-5.5s4.9 2.1 5.5 5.5"/>' +
      '<circle cx="17" cy="9" r="2.4"/><path d="M16 14.6c2.3.2 3.9 2 4.5 4.9"/>',
  },
  {
    route: ROUTES.LIVE_VISION,
    label: "Vision",
    icon: '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
  },
]);

export const deeplitRoboticsRoutes = Object.freeze({
  [ROUTES.MEMORY]: (ctx) => showPage(ROUTES.MEMORY, mountMemoryView, ctx),
  [ROUTES.SPEAKERS]: (ctx) => showPage(ROUTES.SPEAKERS, mountSpeakersView, ctx),
  [ROUTES.LIVE_VISION]: (ctx) => showPage(ROUTES.LIVE_VISION, mountLiveVisionView, ctx),
});

/** Mount a page, its header link marked current until the router leaves it. */
function showPage(route, mountView, ctx) {
  const link = document.querySelector(`.app-shell__actions a[href="${route}"]`);
  if (link) {
    link.classList.add("is-active");
    link.setAttribute("aria-current", "page");
    ctx.signal.addEventListener(
      "abort",
      () => {
        link.classList.remove("is-active");
        link.removeAttribute("aria-current");
      },
      { once: true }
    );
  }
  return mountView(ctx);
}

function addHeaderLinks() {
  const toggle = document.querySelector('[data-component="conversation-toggle"]');
  if (!toggle) throw new Error('[data-component="conversation-toggle"] not found');
  toggle.before(
    ...HEADER_LINKS.map(({ route, label, icon }) =>
      h(
        "a",
        {
          href: route,
          class: "app-shell__icon-btn app-shell__tools",
          "aria-label": `Open ${label.toLowerCase()}`,
          html: `<svg ${ICON_ATTRIBUTES}>${icon}</svg>`,
        },
        h("span", {}, label)
      )
    )
  );
}

/** A part that cannot find its place in Pollen's page is left out, with a warning; the rest of the page works. */
function addPart(name, add) {
  try {
    add();
  } catch (error) {
    console.warn(`Deeplit Robotics: ${name} left out:`, error);
  }
}

/** Add the header links, and Deeplit Robotics' parts of the Settings and Talk views each time they show. */
export function installDeeplitRobotics() {
  addPart("Memory, Speakers and Vision header links", addHeaderLinks);
  const outlet = document.querySelector("#view-outlet");
  if (!outlet) {
    console.warn("Deeplit Robotics: #view-outlet not found; its Settings and Talk parts are left out.");
    return;
  }
  // Ends when the router replaces the view, like the signal the router gives a view.
  let viewLife = new AbortController();
  new MutationObserver((records) => {
    for (const record of records) {
      if (record.removedNodes.length) viewLife.abort();
      for (const view of record.addedNodes) {
        if (!(view instanceof HTMLElement)) continue;
        viewLife = new AbortController();
        const { signal } = viewLife;
        if (view.classList.contains("view--settings")) {
          addPart("connection modes", () => addConnectionModes(view));
          addPart("services section", () => addServicesSection(view));
          addPart("start with the robot", () => addStartupSection(view));
        } else if (view.classList.contains("view--talk")) {
          addPart("Clear button", () => addClearButton(view, signal));
        }
      }
    }
  }).observe(outlet, { childList: true });
}
