/**
 * Voices in the room: one Settings section. Reachy Mini tells the voices apart ("Speaker 1", "Speaker 2") with the
 * deeplit® voice-print service; the switch, starting over, and the recent turns' numbers (in a sheet).
 * Settings imports speakersSection() and places it; everything here ends with `signal`.
 */

import { h, replace, useStyle } from "../core/dom.js";
import { call, describeError } from "../core/rpc.js";
import { plural } from "../core/format.js";
import { button, toggle } from "../ui/controls.js";
import { openSheet, toast } from "../ui/overlay.js";
import { actions, chip, empty, notice, section, skeleton, statusDot } from "../ui/layout.js";

const COLUMNS = Object.freeze(["Time", "Result", "Closeness", "Lead", "Speech"]);

function fixed(value, digits = 2) {
  return value == null ? "–" : Number(value).toFixed(digits);
}

export function speakersSection({ signal } = {}) {
  void useStyle("/static/deeplit_robotics/styles/pages/settings-speakers.css");

  let config = null;

  const state = h("span", { class: "voices__state" });
  const loadNotice = notice();
  const switchRow = toggle("Tell voices apart", {
    description: "Off: every voice is one user, as before.",
    onChange: setEnabled,
    disabled: true,
  });
  const setupNotice = notice("This needs the deeplit® Robotics services. Add their address and API key in ", "warning");
  setupNotice.lastChild.append(h("a", { href: "#/settings", onClick: toServices }, "the services section"), " first.");
  setupNotice.hidden = true;
  const voicesLine = h("div", { class: "voices__heard" }, skeleton(1));
  const resetButton = button("Start over", { size: "sm", icon: "refresh", onClick: reset });
  const recentButton = button("Recent turns", { size: "sm", variant: "ghost", icon: "logs", onClick: openRecent });

  const el = section(
    "Voices in the room",
    {
      id: "voices",
      description: "Reachy Mini tells the voices in the room apart, so it knows who said what. It does not know names.",
      actions: state,
    },
    loadNotice,
    switchRow,
    setupNotice,
    h(
      "p",
      { class: "voices__note" },
      "After each turn the robot sends that turn's sound to the deeplit® voice-print service and groups the prints itself: a new voice becomes “Speaker 2”, “Speaker 3”. The service keeps nothing; the robot keeps the voices in memory only."
    ),
    h(
      "div",
      { class: "voices__heard-block" },
      h("h3", { class: "voices__subhead" }, "Voices heard"),
      voicesLine,
      h(
        "p",
        { class: "voices__note" },
        "Start over when other people come in: the next voice is Speaker 1 again. The robot also starts over by itself after 30 minutes without speech."
      ),
      actions(resetButton, recentButton)
    )
  );

  void load();
  return el;

  async function load() {
    try {
      config = await call("speakers.config");
      loadNotice.clear();
      renderConfig();
    } catch (error) {
      if (signal?.aborted) return;
      loadNotice.show(`Could not read this setting: ${describeError(error)}`, "danger");
      replace(state);
    }
    await loadVoices();
  }

  function renderConfig() {
    switchRow.set(config.enabled);
    switchRow.setDisabled(false);
    setupNotice.hidden = Boolean(config.services_ready);
    const [word, tone] = config.active ? ["On", "success"] : config.enabled ? ["Waiting for setup", "warning"] : ["Off", "neutral"];
    replace(state, statusDot(word, tone));
  }

  async function loadVoices() {
    try {
      const { voices = [] } = await call("speakers.recent");
      if (signal?.aborted) return;
      replace(
        voicesLine,
        voices.length
          ? h(
              "ul",
              { class: "voices__chips", role: "list" },
              voices.map((voice) => h("li", {}, chip(`Speaker ${voice.number}`, { tone: "purple" }), h("span", { class: "voices__count mono" }, plural(voice.turns, "turn"))))
            )
          : h("p", { class: "voices__none" }, config && !config.active ? "None: the switch is off or waiting for setup." : "None yet. Voices appear after the first turns.")
      );
    } catch (error) {
      if (signal?.aborted) return;
      replace(voicesLine, h("p", { class: "voices__none" }, `Could not load the voices heard: ${describeError(error)}`));
    }
  }

  async function setEnabled(enabled) {
    try {
      config = await call("speakers.set_config", { enabled });
      renderConfig();
      toast(config.active ? "On. The conversation restarts to use it." : enabled ? "On, once the services are set up." : "Off.", {
        tone: "success",
      });
    } catch (error) {
      toast(`Could not change it: ${describeError(error)}`, { tone: "danger" });
      throw error;
    }
  }

  async function reset() {
    resetButton.setBusy(true, "Starting over");
    try {
      await call("speakers.reset");
      toast("Voices forgotten: the next voice is Speaker 1.", { tone: "success" });
      await loadVoices();
    } catch (error) {
      toast(`Could not start over: ${describeError(error)}`, { tone: "danger" });
    } finally {
      resetButton.setBusy(false);
    }
  }

  function openRecent() {
    const body = h("div", { class: "voices__recent" }, skeleton(4));
    const status = notice();
    const refresh = button("Refresh", { size: "sm", icon: "refresh", onClick: () => fill() });
    openSheet({
      title: "Recent turns",
      description:
        "What the robot decided for the last turns, newest first: numbers only, no words or sound. Closeness is how near the turn's voice came to the nearest voice heard (1 is identical); lead is how far ahead of the next voice. They help set the thresholds for this room.",
      content: h("div", {}, status, body),
      footer: [refresh],
      size: "lg",
      signal,
    });
    void fill();

    async function fill() {
      refresh.setBusy(true, "Refreshing");
      try {
        const { turns = [] } = await call("speakers.recent");
        status.clear();
        replace(body, turns.length ? table(turns) : empty({ icon: "speakers", title: "No turns yet", text: "Talk to Reachy Mini with the switch on; each turn's result appears here." }));
      } catch (error) {
        status.show(`Could not load the recent turns: ${describeError(error)}`, "danger");
        if (body.querySelector(".skeleton")) replace(body);
      } finally {
        refresh.setBusy(false);
      }
    }
  }
}

/** On the Settings page already: scroll to its services section when there is one, else let the link open Settings. */
function toServices(event) {
  const target =
    document.getElementById("services") ||
    [...document.querySelectorAll(".section")].find((el) => el.id !== "voices" && /services/i.test(el.querySelector(".section__title")?.textContent || ""));
  if (!target) return;
  event.preventDefault();
  target.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
}

function table(turns) {
  return h(
    "table",
    { class: "voices__table" },
    h("thead", {}, h("tr", {}, COLUMNS.map((title) => h("th", { scope: "col" }, title)))),
    h(
      "tbody",
      {},
      turns.map((turn) =>
        h(
          "tr",
          {},
          h("td", { dataset: { label: "Time" }, class: "mono" }, new Date(turn.at).toLocaleTimeString()),
          h(
            "td",
            { dataset: { label: "Result" } },
            h(
              "span",
              { class: "voices__result" },
              turn.label
                ? [h("span", { class: "voices__label" }, turn.label), turn.new ? chip("New", { tone: "purple" }) : null]
                : h("span", { class: "voices__unsure" }, `No speaker: ${turn.reason || "unknown"}`)
            )
          ),
          h("td", { dataset: { label: "Closeness" }, class: "mono" }, fixed(turn.score)),
          h("td", { dataset: { label: "Lead" }, class: "mono" }, fixed(turn.lead)),
          h("td", { dataset: { label: "Speech" }, class: "mono" }, turn.speech_seconds == null ? "–" : `${fixed(turn.speech_seconds, 1)} s`)
        )
      )
    )
  );
}
