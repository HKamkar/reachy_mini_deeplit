/**
 * Theme: follows the device unless the owner picks one (saved in this browser), or Pollen's desktop app asks with
 * ?theme=dark|light, which wins for that window.
 */

import { observable } from "./store.js";

const KEY = "deeplit-robotics.theme";
const CHOICES = ["system", "dark", "light"];

function saved() {
  try {
    const value = localStorage.getItem(KEY);
    return CHOICES.includes(value) ? value : "system";
  } catch {
    return "system";
  }
}

/** "system", "dark" or "light". */
export const themeChoice = observable(saved());

/** Show a theme ("system", "dark" or "light") without saving it as the owner's choice. */
export function applyTheme(choice) {
  const forced = new URLSearchParams(location.search).get("theme");
  const theme = forced === "dark" || forced === "light" ? forced : choice;
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    const dark = theme === "dark" || (theme === "system" && !matchMedia("(prefers-color-scheme: light)").matches);
    meta.content = dark ? "#000220" : "#f3f5fd";
  }
}

export function startTheme() {
  themeChoice.watch(applyTheme);
  matchMedia("(prefers-color-scheme: light)").addEventListener("change", () => applyTheme(themeChoice.get()));
}

export function setTheme(choice) {
  if (!CHOICES.includes(choice)) return;
  try {
    localStorage.setItem(KEY, choice);
  } catch {
    // private windows: this visit only
  }
  themeChoice.set(choice);
}
