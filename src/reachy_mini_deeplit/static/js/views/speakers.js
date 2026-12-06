/** Speakers view: tell the voices in the room apart ("Speaker 1", "Speaker 2"), with the voice-print service. */

import { checkSpeakersService, describeError, getSpeakersConfig, resetSpeakers, setSpeakersConfig } from "../api.js";
import { h } from "../ui.js";

export async function mountSpeakersView({ outlet }) {
  let config = null;

  const urlInput = h("input", {
    class: "settings-input",
    type: "url",
    name: "speakers_url",
    placeholder: "https://…azurecontainerapps.io",
    autocomplete: "off",
    spellcheck: "false",
  });
  const keyInput = h("input", {
    class: "settings-input",
    type: "password",
    name: "speakers_api_key",
    autocomplete: "off",
    placeholder: "API key",
  });
  const enabledInput = h("input", { type: "checkbox", name: "speakers_enabled" });
  const saveButton = h("button", { type: "button", class: "btn btn--primary" }, "Save");
  const checkButton = h("button", { type: "button", class: "btn btn--secondary" }, "Check connection");
  const resetButton = h("button", { type: "button", class: "btn btn--secondary" }, "Start over");
  const status = h("p", { class: "settings-status", role: "status", "aria-live": "polite" });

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
        h("h2", { class: "settings-section-title" }, "Voice-print service"),
        h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "Address"), urlInput),
        h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "API key"), keyInput),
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
          "After each turn the robot sends that turn's sound to this service and gets back a voice print. It " +
            'groups the prints itself: a new voice becomes "Speaker 2", "Speaker 3". The service keeps nothing; ' +
            "the robot keeps the voices in memory only and forgets them when the app restarts. On Azure the robot " +
            "waits for the voice before it answers (a fraction of a second)."
        ),
        h("div", { class: "settings-actions" }, saveButton, checkButton),
        status
      ),
      h(
        "section",
        { class: "settings-section" },
        h("h2", { class: "settings-section-title" }, "Voices heard"),
        h(
          "p",
          { class: "settings-hint" },
          "Start over when other people come in: the next voice is Speaker 1 again. The robot also starts over by " +
            "itself after 30 minutes without speech."
        ),
        h("div", { class: "settings-actions" }, resetButton)
      )
    )
  );

  function say(message, isError = false) {
    status.textContent = message;
    status.classList.toggle("is-error", isError);
  }

  function render() {
    urlInput.value = config?.url || "";
    keyInput.value = "";
    keyInput.placeholder = config?.has_api_key ? "Saved (type to replace)" : "API key";
    enabledInput.checked = Boolean(config?.enabled);
  }

  saveButton.addEventListener("click", async () => {
    const changes = { enabled: enabledInput.checked };
    if (urlInput.value.trim()) changes.url = urlInput.value.trim();
    if (keyInput.value.trim()) changes.api_key = keyInput.value.trim();
    try {
      config = await setSpeakersConfig(changes);
      render();
      say(config.active ? "Saved. The conversation restarts to use it." : "Saved.");
    } catch (error) {
      say(`Failed: ${describeError(error)}`, true);
    }
  });

  checkButton.addEventListener("click", async () => {
    try {
      await checkSpeakersService();
      say("Connected.");
    } catch (error) {
      say(`Not connected: ${describeError(error)}`, true);
    }
  });

  resetButton.addEventListener("click", async () => {
    try {
      await resetSpeakers();
      say("Voices forgotten: the next voice is Speaker 1.");
    } catch (error) {
      say(`Failed: ${describeError(error)}`, true);
    }
  });

  try {
    config = await getSpeakersConfig();
    render();
  } catch (error) {
    say(`Could not load the settings: ${describeError(error)}`, true);
  }
}
