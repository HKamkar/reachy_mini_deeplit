/** deeplit® Robotics' app for Reachy Mini: boot. Shell first, then the page; each page loads when first opened. */

import { h } from "./core/dom.js";
import { connect } from "./core/rpc.js";
import { createRouter } from "./core/router.js";
import { startRobotState } from "./core/robot.js";
import { startTheme } from "./core/theme.js";
import { startInstall } from "./core/install.js";
import { mountShell } from "./ui/shell.js";
import { empty } from "./ui/layout.js";
import { button } from "./ui/controls.js";

const ROUTES = [
  { name: "talk", path: "#/", load: () => import("./pages/talk.js") },
  { name: "personalities", path: "#/personalities", load: () => import("./pages/personalities.js") },
  { name: "memory", path: "#/memory", load: () => import("./pages/memory.js") },
  { name: "vision", path: "#/vision", load: () => import("./pages/vision.js") },
  { name: "tools", path: "#/tools", load: () => import("./pages/tools.js") },
  { name: "settings", path: "#/settings", load: () => import("./pages/settings.js") },
  { name: "accessory", path: "#/accessory", load: () => import("./pages/accessory.js") },
];

function boot() {
  startTheme();
  connect();
  startRobotState();
  startInstall();
  const { main } = mountShell(document.getElementById("app"));
  const router = createRouter(ROUTES, {
    outlet: main,
    fallback: "#/",
    onError: (error, outlet) => {
      outlet.replaceChildren(
        h(
          "div",
          { class: "page-error" },
          empty({
            icon: "alert",
            title: "This page could not open",
            text: String(error?.message || error),
            action: button("Reload", { variant: "secondary", icon: "refresh", onClick: () => location.reload() }),
          })
        )
      );
    },
  });
  // Speakers became a section of Settings: an old link or bookmark still lands there.
  if (location.hash.startsWith("#/speakers")) history.replaceState(null, "", "#/settings");
  router.start();

  // The header gets its hairline once the page scrolls.
  const sentinel = h("div", { "aria-hidden": "true", style: { position: "absolute", top: "0", height: "1px", width: "1px" } });
  document.body.prepend(sentinel);
  new IntersectionObserver(([entry]) => {
    document.documentElement.toggleAttribute("data-scrolled", !entry.isIntersecting);
  }).observe(sentinel);
}

boot();
