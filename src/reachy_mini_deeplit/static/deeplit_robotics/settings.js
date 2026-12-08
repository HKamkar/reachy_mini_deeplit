/**
 * Deeplit Robotics' parts of Pollen's Settings view: two more connection modes, its own services, and the switch that
 * starts the app with the robot.
 * Pollen's connection form tells them about itself with two events: `connection:payload` (detail: the
 * backend.config payload, before it is sent) and `connection:status` (detail: the conversation.status payload).
 */

import { describeError } from "../js/api.js";
import { h } from "../js/ui.js";
import { checkServices, getServicesConfig, getStartupConfig, setServicesConfig, setStartupEnabled } from "./api.js";
import { setStatus } from "./ui.js";

const AZURE_MODE = "azure";

// Pollen's view shows an option's data-hint for a mode it has no hint of its own for.
const CONNECTION_MODES = Object.freeze([
  {
    value: AZURE_MODE,
    label: "Azure OpenAI",
    hint: "Uses your own Azure OpenAI realtime deployment. The key stays on the robot and is never shown again.",
  },
  {
    value: "deeplit",
    label: "Deeplit Robotics voice",
    hint: "Uses Deeplit's own voice server, at the Deeplit Robotics services address and key below.",
  },
]);

function keyPlaceholder(hasSavedKey, missingText) {
  return hasSavedKey ? "Saved. Leave empty to keep it" : missingText;
}

/** The connection mode select and its form; their absence is an error (see installDeeplitRobotics). */
function connectionForm(view) {
  const modeSelect = view.querySelector('select[name="hf_mode"]');
  if (!modeSelect?.form) throw new Error('select[name="hf_mode"] in a form not found');
  return { modeSelect, form: modeSelect.form };
}

/** Azure OpenAI and Deeplit Robotics voice, with the Azure fields. */
export function addConnectionModes(view) {
  const { modeSelect, form } = connectionForm(view);
  const localFields = form.querySelector('[data-role="hf-local-fields"]');
  if (!localFields) throw new Error('[data-role="hf-local-fields"] not found');

  modeSelect.append(...CONNECTION_MODES.map(({ value, label, hint }) => h("option", { value, dataset: { hint } }, label)));
  const endpointInput = h("input", {
    type: "url",
    name: "azure_endpoint",
    autocomplete: "off",
    spellcheck: "false",
    placeholder: "https://your-resource.openai.azure.com",
    class: "settings-input",
  });
  const deploymentInput = h("input", {
    type: "text",
    name: "azure_deployment",
    autocomplete: "off",
    spellcheck: "false",
    placeholder: "gpt-realtime-2.1-mini",
    class: "settings-input",
  });
  const keyInput = h("input", {
    type: "password",
    name: "azure_api_key",
    autocomplete: "new-password",
    class: "settings-input",
  });
  const azureFields = h(
    "div",
    { class: "settings-form", "data-role": "azure-fields" },
    h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "Endpoint"), endpointInput),
    h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "Deployment"), deploymentInput),
    h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "API key"), keyInput)
  );
  localFields.after(azureFields);
  let hasSavedKey = false;

  function syncAzureFields() {
    const isAzure = modeSelect.value === AZURE_MODE;
    azureFields.style.display = isAzure ? "" : "none";
    // Pollen's form is aria-busy while it saves.
    for (const input of [endpointInput, deploymentInput, keyInput]) {
      input.disabled = !isAzure || form.hasAttribute("aria-busy");
    }
    endpointInput.required = isAzure;
    deploymentInput.required = isAzure;
    // A saved key is kept when the field stays empty, so it is only required the first time.
    keyInput.required = isAzure && !hasSavedKey;
    keyInput.placeholder = keyPlaceholder(hasSavedKey, "Key 1 or Key 2 from the Azure portal");
  }

  modeSelect.addEventListener("change", syncAzureFields);
  new MutationObserver(syncAzureFields).observe(form, { attributeFilter: ["aria-busy"] });
  form.addEventListener("connection:payload", ({ detail: payload }) => {
    if (payload.hf_mode !== AZURE_MODE) return;
    payload.azure_endpoint = endpointInput.value.trim();
    payload.azure_deployment = deploymentInput.value.trim();
    if (keyInput.value.trim()) payload.azure_api_key = keyInput.value.trim();
  });
  form.addEventListener("connection:status", ({ detail: status }) => {
    if (status?.azure_endpoint) endpointInput.value = status.azure_endpoint;
    if (status?.azure_deployment) deploymentInput.value = status.azure_deployment;
    hasSavedKey = Boolean(status?.has_azure_api_key);
    keyInput.value = "";
    syncAzureFields();
    // Pollen's status list, rendered just before, shows the raw value of a mode it has no label for.
    const mode = CONNECTION_MODES.find(({ value }) => value === status?.hf_connection_mode);
    if (!mode) return;
    for (const cell of view.querySelectorAll(".settings-status-value")) {
      if (cell.textContent === mode.value) cell.textContent = mode.label;
    }
  });
  syncAzureFields();
}

/** One address and one key for all of Deeplit's cloud services, after the connection section; and the version. */
export function addServicesSection(view) {
  const { form } = connectionForm(view);
  const connectionSection = form.closest(".settings-section");
  if (!connectionSection) throw new Error("the connection .settings-section not found");

  const urlInput = h("input", {
    class: "settings-input",
    type: "url",
    name: "services_url",
    placeholder: "https://…azurecontainerapps.io",
    autocomplete: "off",
    spellcheck: "false",
  });
  const keyInput = h("input", {
    class: "settings-input",
    type: "password",
    name: "services_api_key",
    autocomplete: "off",
    placeholder: "API key",
  });
  const saveButton = h("button", { type: "button", class: "btn btn--primary" }, "Save");
  const checkButton = h("button", { type: "button", class: "btn btn--secondary" }, "Check connection");
  const status = h("p", { class: "settings-status", role: "status", "aria-live": "polite" });
  const version = h("dd", { class: "settings-status-value" }, "Loading…");

  function render(config) {
    urlInput.value = config?.url || "";
    keyInput.value = "";
    keyInput.placeholder = keyPlaceholder(config?.has_api_key, "API key");
  }

  saveButton.addEventListener("click", async () => {
    const changes = {};
    if (urlInput.value.trim()) changes.url = urlInput.value.trim();
    if (keyInput.value.trim()) changes.api_key = keyInput.value.trim();
    if (!Object.keys(changes).length) return setStatus(status, "Nothing to save.");
    try {
      render(await setServicesConfig(changes));
      setStatus(status, "Saved.");
    } catch (error) {
      setStatus(status, `Failed: ${describeError(error)}`, true);
    }
  });

  checkButton.addEventListener("click", async () => {
    try {
      await checkServices();
      setStatus(status, "Connected.");
    } catch (error) {
      setStatus(status, `Not connected: ${describeError(error)}`, true);
    }
  });

  form.addEventListener("connection:status", ({ detail: payload }) => {
    version.textContent = payload?.app_version ? `Reachy Mini Deeplit Robotics ${payload.app_version}` : "-";
  });

  getServicesConfig()
    .then(render)
    .catch((error) => setStatus(status, `Could not load: ${describeError(error)}`, true));

  connectionSection.after(
    h(
      "section",
      { class: "settings-section" },
      h("h2", { class: "settings-section-title" }, "Deeplit Robotics services"),
      h(
        "div",
        { class: "settings-form" },
        h(
          "p",
          { class: "settings-hint" },
          "One address and one API key for all of Deeplit's own cloud services, such as telling voices apart " +
            "(Speakers). New services use the same ones. Saved on the robot, readable by its owner only."
        ),
        h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "Address"), urlInput),
        h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "API key"), keyInput),
        h("div", { class: "settings-actions" }, saveButton, checkButton),
        status,
        h(
          "dl",
          { class: "settings-status-grid" },
          h("div", { class: "settings-status-row" }, h("dt", { class: "settings-status-label" }, "Version"), version)
        )
      )
    )
  );
}

// The app as the daemon's startup app: it starts at wake-up and on an antenna touch, with no Reachy Mini app open.
export function addStartupSection(view) {
  const servicesSection = [...view.querySelectorAll(".settings-section")].find((section) =>
    section.querySelector(".settings-section-title")?.textContent.includes("Deeplit Robotics services")
  );
  if (!servicesSection) throw new Error("the Deeplit Robotics services section not found");

  // The address to open this page at in a browser: where it is open now, unless that is the robot itself.
  const local = ["0.0.0.0", "localhost", "127.0.0.1"].includes(location.hostname);
  const address = local ? "http://reachy-mini.local:7860" : location.origin;
  const toggle = h("input", { type: "checkbox", name: "start_with_robot", disabled: "disabled" });
  const status = h("p", { class: "settings-status", role: "status", "aria-live": "polite" });

  function render(config) {
    toggle.checked = Boolean(config?.enabled);
    toggle.disabled = !config?.available;
    if (!config?.available) {
      setStatus(status, "This robot's software cannot start an app by itself yet: update the robot first.", true);
    } else if (config.enabled) {
      setStatus(status, "Starts when the robot wakes up, and when you touch an antenna while no app runs.");
    } else if (config.startup_app) {
      setStatus(status, `The robot starts ${config.startup_app} by itself now; switch on to start this app instead.`);
    } else {
      setStatus(status, "Off: start the app from the Reachy Mini app.");
    }
  }

  toggle.addEventListener("change", async () => {
    const wanted = toggle.checked;
    toggle.disabled = true;
    setStatus(status, "Saving…");
    try {
      render(await setStartupEnabled(wanted));
    } catch (error) {
      toggle.checked = !wanted;
      toggle.disabled = false;
      setStatus(status, `Failed: ${describeError(error)}`, true);
    }
  });

  getStartupConfig()
    .then(render)
    .catch((error) => setStatus(status, `Could not ask the robot: ${describeError(error)}`, true));

  servicesSection.after(
    h(
      "section",
      { class: "settings-section" },
      h("h2", { class: "settings-section-title" }, "Start with the robot"),
      h(
        "div",
        { class: "settings-form" },
        h(
          "label",
          { class: "settings-toggle" },
          toggle,
          h(
            "span",
            {},
            h("strong", {}, "Start Reachy Mini Deeplit Robotics with the robot"),
            h(
              "span",
              { class: "settings-hint" },
              "No Reachy Mini app needed, and better closed: while it is open the robot streams video and sound " +
                `to it, about 40% of its processor. Open this page in a browser instead: ${address}`
            )
          )
        ),
        status
      )
    )
  );
}
