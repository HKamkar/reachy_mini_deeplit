/** Speakers page: tell the voices in the room apart ("Speaker 1", "Speaker 2"), with the voice-print service. */

import { describeError } from "../js/api.js";
import { ROUTES } from "../js/constants.js";
import { h } from "../js/ui.js";
import { getRecentSpeakers, getSpeakersConfig, resetSpeakers, setSpeakersEnabled } from "./api.js";
import { plural, setStatus } from "./ui.js";

/** Opens Settings through the header's gear, so closing Settings comes back to this page. */
function openSettings(event) {
  const gear = document.querySelector('[data-action="open-settings"]');
  if (!gear) return;
  event.preventDefault();
  gear.click();
}

export async function mountSpeakersView({ outlet }) {
  let config = null;

  const enabledInput = h("input", { type: "checkbox", name: "speakers_enabled" });
  const servicesHint = h(
    "p",
    { class: "settings-hint", hidden: true },
    "Set the Deeplit Robotics services address and API key in ",
    h("a", { href: ROUTES.SETTINGS, onClick: openSettings }, "Settings"),
    " first."
  );
  const resetButton = h("button", { type: "button", class: "btn btn--secondary" }, "Start over");
  const status = h("p", { class: "settings-status", role: "status", "aria-live": "polite" });
  const refreshButton = h("button", { type: "button", class: "btn btn--secondary" }, "Refresh");
  const voicesLine = h("p", { class: "settings-hint" });
  const recentBody = h("tbody");

  outlet.replaceChildren(
    h(
      "section",
      { class: "view view--speakers" },
      h(
        "header",
        { class: "view-header" },
        h("h1", { class: "view-title" }, "Speakers"),
        h(
          "p",
          { class: "view-subtitle" },
          "The robot tells the voices in the room apart, so it knows who said what. It does not know names."
        )
      ),
      h(
        "section",
        { class: "settings-section" },
        h("h2", { class: "settings-section-title" }, "Telling voices apart"),
        h(
          "div",
          { class: "settings-form" },
          h(
            "label",
            { class: "settings-toggle" },
            enabledInput,
            h(
              "span",
              {},
              h("strong", {}, "Tell voices apart"),
              h("span", { class: "settings-hint" }, "Off: every voice is one user, as before.")
            )
          ),
          h(
            "p",
            { class: "settings-hint" },
            "After each turn the robot sends that turn's sound to Deeplit's voice-print service and groups the " +
              'prints itself: a new voice becomes "Speaker 2", "Speaker 3". The service keeps nothing; the robot ' +
              "keeps the voices in memory only. On Azure the robot waits for the voice before it answers (a fraction " +
              "of a second)."
          ),
          servicesHint,
          status
        )
      ),
      h(
        "section",
        { class: "settings-section" },
        h("h2", { class: "settings-section-title" }, "Voices heard"),
        h(
          "div",
          { class: "settings-form" },
          h(
            "p",
            { class: "settings-hint" },
            "Start over when other people come in: the next voice is Speaker 1 again. The robot also starts over " +
              "by itself after 30 minutes without speech."
          ),
          h("div", { class: "settings-actions" }, resetButton)
        )
      ),
      h(
        "section",
        { class: "settings-section" },
        h("h2", { class: "settings-section-title" }, "Recent turns"),
        h(
          "div",
          { class: "settings-form" },
          h(
            "p",
            { class: "settings-hint" },
            "What the robot decided for the last turns, newest first: numbers only, no words or sound. Closeness " +
              "is how near the turn's voice came to the nearest voice heard (1 is identical); lead is how far ahead " +
              "of the next voice. These numbers help set the thresholds for the voices in this room."
          ),
          voicesLine,
          h(
            "div",
            { class: "speakers-recent" },
            h(
              "table",
              { class: "speakers-recent__table" },
              h(
                "thead",
                {},
                h("tr", {}, ...["Time", "Result", "Closeness", "Lead", "Speech"].map((title) => h("th", {}, title)))
              ),
              recentBody
            )
          ),
          h("div", { class: "settings-actions" }, refreshButton)
        )
      )
    )
  );

  function render() {
    enabledInput.checked = Boolean(config?.enabled);
    servicesHint.hidden = Boolean(config?.services_ready);
  }

  enabledInput.addEventListener("change", async () => {
    try {
      config = await setSpeakersEnabled(enabledInput.checked);
      render();
      setStatus(
        status,
        config.active
          ? "On. The conversation restarts to use it."
          : enabledInput.checked
            ? "On, once the services are set."
            : "Off."
      );
    } catch (error) {
      enabledInput.checked = !enabledInput.checked;
      setStatus(status, `Failed: ${describeError(error)}`, true);
    }
  });

  function fmt(value, digits = 2) {
    return value == null ? "-" : Number(value).toFixed(digits);
  }

  async function refreshRecent() {
    try {
      const { voices, turns } = await getRecentSpeakers();
      voicesLine.textContent = voices.length
        ? `Voices heard: ${voices.map((voice) => `Speaker ${voice.number} (${plural(voice.turns, "turn")})`).join(", ")}.`
        : "No voices heard yet.";
      recentBody.replaceChildren(
        ...(turns.length
          ? turns.map((turn) =>
              h(
                "tr",
                {},
                h("td", {}, new Date(turn.at).toLocaleTimeString()),
                h("td", {}, turn.label ? `${turn.label}${turn.new ? " (new)" : ""}` : `none: ${turn.reason || "?"}`),
                h("td", {}, fmt(turn.score)),
                h("td", {}, fmt(turn.lead)),
                h("td", {}, turn.speech_seconds == null ? "-" : `${fmt(turn.speech_seconds, 1)} s`)
              )
            )
          : [h("tr", {}, h("td", { colspan: "5" }, "No turns yet."))])
      );
    } catch (error) {
      setStatus(status, `Could not load recent turns: ${describeError(error)}`, true);
    }
  }

  refreshButton.addEventListener("click", refreshRecent);

  resetButton.addEventListener("click", async () => {
    try {
      await resetSpeakers();
      setStatus(status, "Voices forgotten: the next voice is Speaker 1.");
      await refreshRecent();
    } catch (error) {
      setStatus(status, `Failed: ${describeError(error)}`, true);
    }
  });

  try {
    config = await getSpeakersConfig();
    render();
    await refreshRecent();
  } catch (error) {
    setStatus(status, `Could not load the settings: ${describeError(error)}`, true);
  }
}
