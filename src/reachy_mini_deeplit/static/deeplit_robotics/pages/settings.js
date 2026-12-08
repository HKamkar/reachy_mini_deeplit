/**
 * Settings: how Reachy Mini connects, speaks, moves and starts, and how this page looks. Long, so it is cut into
 * sections that each load, save and fail on their own; on a wide screen a sticky index sits beside them.
 *
 * Keeps every function of Pollen's Settings view (connection, voice, speech, gestures, response timings, status)
 * and of deeplit® Robotics' additions (its voice mode, its services, start with the robot, the version).
 */

import { h, on, useStyle } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { call, connection, describeError } from "../core/rpc.js";
import { setTheme, themeChoice } from "../core/theme.js";
import { install, installState } from "../core/install.js";
import { personalityName } from "../core/format.js";
import { button, field, input, segmented, select, toggle } from "../ui/controls.js";
import { actions, chip, facts, notice, pageHeader, row, rows, section, skeleton, statusDot } from "../ui/layout.js";
import { SHOW_TIMINGS_KEY } from "./talk.js";

const MODES = Object.freeze([
  { value: "deployed", label: "Hosted", hint: "Uses the hosted Hugging Face service. No API key needed." },
  { value: "local", label: "Local", hint: "Connects straight to a server at the host and port below." },
  {
    value: "deeplit",
    label: "deeplit® Robotics voice",
    hint: "Uses the deeplit® voice server, at the deeplit® Robotics services address and key.",
  },
]);
const DEFAULT_HOST = "localhost";
const DEFAULT_PORT = 8765;

const BACKEND_STATES = Object.freeze({
  connected: ["Connected", "success"],
  connecting: ["Connecting", "warning"],
  disconnected: ["Disconnected", "danger"],
  not_started: ["Not started", "neutral"],
  restart_required: ["Restart needed", "warning"],
  waiting_for_config: ["Waiting for a connection setting", "warning"],
});

// Calmest first; the robot maps each to how sure the gesture model must be.
const GESTURE_LEVELS = Object.freeze([
  { value: "when_necessary", label: "When necessary", hint: "Only for clearly emotional sentences." },
  { value: "when_sure", label: "When sure", hint: "When the model is confident a gesture fits. The default." },
  { value: "when_unsure", label: "Even when unsure", hint: "More gestures, including some that do not fit." },
  {
    value: "every_sentence",
    label: "Every sentence",
    hint: "Also fills the robot's other sentences with a calm nod or thinking look, unless it already reacted to you.",
  },
]);

const SECTIONS = Object.freeze([
  ["connection", "Connection"],
  ["services", "deeplit® Robotics services"],
  ["speakers", "Voices in the room"],
  ["speech", "Speech"],
  ["movement", "Movement"],
  ["startup", "Start with the robot"],
  ["appearance", "Appearance"],
  ["about", "About"],
]);

const isOn = (toggleRow) => toggleRow.control.getAttribute("aria-checked") === "true";

export async function mount({ root, signal }) {
  await useStyle("/static/deeplit_robotics/styles/pages/settings.css");

  /* conversation.status feeds five sections: one request, shared; Try again asks again. */
  let statusRequest = null;
  const getStatus = (fresh = false) => {
    if (fresh || !statusRequest) {
      statusRequest = call("conversation.status");
      statusRequest.catch(() => (statusRequest = null));
    }
    return statusRequest;
  };
  // Whether the services address and key are saved: deeplit® Robotics voice needs them.
  let servicesReady = null;
  // Set by the connection section once built: the services section tells it when their state changes.
  let syncConnection = () => {};
  const statusWatchers = new Set();
  const publishStatus = (status) => statusWatchers.forEach((fn) => fn(status));

  const sections = h("div", { class: "settings__sections" });
  const index = buildIndex();
  root.append(
    pageHeader("Settings", { lede: "How Reachy Mini connects, speaks, moves and starts. Each part saves on its own." }),
    h("div", { class: "settings" }, index, sections)
  );

  const connectionPart = part("connection", "Connection", {
    description: "The voice service Reachy Mini talks through.",
  });
  const servicesBadge = h("div", { class: "settings__badge" });
  const servicesPart = part("services", "deeplit® Robotics services", {
    actions: servicesBadge,
    description:
      "One address and one API key for every deeplit® Robotics cloud service, such as telling voices apart. " +
      "New services use the same ones. Saved on the robot, readable by its owner only.",
  });
  const speakersSlot = h("div", { class: "settings__slot", id: "speakers" });
  const speechPart = part("speech", "Speech", { description: "How Reachy Mini sounds, listens and remembers." });
  const movementPart = part("movement", "Movement", { description: "What Reachy Mini does with its head while it talks." });
  const startupPart = part("startup", "Start with the robot", {
    description: "Start this app when the robot wakes up, with no Reachy Mini app open.",
  });
  const appearancePart = part("appearance", "Appearance", { description: "Saved in this browser only." });
  const aboutPart = part("about", "About");

  // Index entry -> its section element.
  const targets = {
    connection: connectionPart.el,
    services: servicesPart.el,
    speech: speechPart.el,
    movement: movementPart.el,
    startup: startupPart.el,
    appearance: appearancePart.el,
    about: aboutPart.el,
  };
  sections.append(
    connectionPart.el,
    servicesPart.el,
    speakersSlot,
    speechPart.el,
    movementPart.el,
    startupPart.el,
    appearancePart.el,
    aboutPart.el
  );

  // Voices in the room comes from its own module; Settings stands without it.
  import("./settings-speakers.js")
    .then((module) => {
      if (signal.aborted) return;
      const el = module.speakersSection({ signal });
      if (!el) return;
      // Its own id stays (its heading is labelled by it); the index finds it through targets.
      targets.speakers = el;
      speakersSlot.replaceWith(el);
      watchIndex();
    })
    .catch(() => {
      speakersSlot.remove();
      index.querySelector('[data-target="speakers"]')?.remove();
    });

  fill(connectionPart, () => getStatus(true), buildConnection);
  fill(servicesPart, () => call("services.config"), buildServices);
  fill(speechPart, () => Promise.all([getStatus(), loadVoices()]), buildSpeech);
  fill(movementPart, () => getStatus(), buildMovement);
  fill(startupPart, () => call("startup.config"), buildStartup);
  appearancePart.body.replaceChildren(...buildAppearance());
  fill(aboutPart, () => getStatus(), buildAbout);

  watchIndex();

  /* The connection's state changes on its own (reconnecting, a restart): look again every few seconds. */
  const poll = setInterval(async () => {
    if (document.hidden || connection.get() !== "online") return;
    try {
      publishStatus(await call("conversation.status", {}, { timeoutMs: 4000, waitMs: 2000 }));
    } catch {
      // the next round tries again
    }
  }, 5000);
  signal.addEventListener("abort", () => clearInterval(poll), { once: true });

  /* Sections */

  function part(id, title, { description, actions: headActions } = {}) {
    const body = h("div", { class: "settings__body" }, skeleton(3));
    const el = section(title, { id, description, actions: headActions }, body);
    el.classList.add("settings__section");
    return { el, body, id, title };
  }

  /** Load a section's data, then build it; a failure stays in that section, with a way to try again. */
  async function fill(target, load, build) {
    target.body.replaceChildren(skeleton(3));
    try {
      const data = await load();
      if (signal.aborted) return;
      target.body.replaceChildren(...[build(data)].flat().filter(Boolean));
    } catch (error) {
      if (signal.aborted) return;
      target.body.replaceChildren(
        notice(`Could not load this part: ${describeError(error)}`, "danger"),
        actions(button("Try again", { size: "sm", icon: "refresh", onClick: () => fill(target, load, build) }))
      );
    }
  }

  function buildConnection(status) {
    const known = MODES.some((mode) => mode.value === status.hf_connection_mode);
    const modeSelect = select(MODES, { value: known ? status.hf_connection_mode : MODES[0].value, name: "hf_mode" });
    const modeField = field("Connects to", modeSelect, { hint: MODES[0].hint });
    const hostInput = input({ value: status.hf_direct_host || DEFAULT_HOST, placeholder: DEFAULT_HOST, name: "hf_host" });
    const portInput = input({ type: "number", value: String(status.hf_direct_port || DEFAULT_PORT), name: "hf_port", inputmode: "numeric" });
    Object.assign(portInput, { min: 1, max: 65535, step: 1 });
    const hostField = field("Host or IP address", hostInput);
    const portField = field("Port", portInput);
    const localFields = h("div", { class: "settings__pair" }, hostField, portField);
    const servicesHint = notice();
    const saveButton = button("Save connection", { type: "submit", variant: "secondary" });
    const result = notice();
    const unknownMode = known
      ? null
      : notice(
          `The robot uses a connection this page does not offer (${status.hf_connection_mode || "none"}). Choose one and save.`,
          "warning"
        );

    const state = h("div", { class: "settings__state" });
    const form = h(
      "form",
      { class: "settings__form", novalidate: true },
      unknownMode,
      modeField,
      localFields,
      servicesHint,
      actions(saveButton, result)
    );

    function renderState(next) {
      const [word, tone] = next.backend_connected
        ? BACKEND_STATES.connected
        : BACKEND_STATES[next.backend_connection_state] || ["Unavailable", "warning"];
      const mode = MODES.find((m) => m.value === next.hf_connection_mode);
      state.replaceChildren(
        ...[
        facts([
          ["Status", statusDot(word, tone)],
          ["Connected through", mode?.label || next.hf_connection_mode || "Not set"],
          next.hf_connection_mode === "local"
            ? ["Server", h("span", { class: "mono" }, `${next.hf_direct_host || "?"}:${next.hf_direct_port || DEFAULT_PORT}`)]
            : null,
          ["Setup", next.has_hf_connection ? "Complete" : "Missing"],
        ]),
        next.backend_error ? notice(`The voice service said: ${next.backend_error}`, "warning") : null,
        next.requires_restart
          ? notice("A change waits for a restart: restart the app from the Reachy Mini app to apply it.", "warning")
          : null,
        ].filter(Boolean)
      );
    }

    function sync() {
      const mode = modeSelect.control.value;
      const local = mode === "local";
      localFields.hidden = !local;
      hostInput.disabled = portInput.disabled = !local;
      modeField.querySelector(".field__hint").textContent = MODES.find((m) => m.value === mode)?.hint || "";
      modeField.setError("");
      if (mode === "deeplit" && servicesReady === false) {
        servicesHint.show("Add the deeplit® Robotics services address and API key below first.", "warning");
      } else {
        servicesHint.clear();
      }
    }
    syncConnection = sync;

    on(modeSelect.control, "change", sync, signal);
    on(
      form,
      "submit",
      async (event) => {
        event.preventDefault();
        if (saveButton.disabled) return;
        const mode = modeSelect.control.value;
        const payload = { hf_mode: mode };
        hostField.setError("");
        portField.setError("");
        if (mode === "local") {
          const host = hostInput.value.trim();
          const port = Number(portInput.value);
          if (!host) return hostField.setError("Enter a host name or IP address.");
          if (/[/?#]|:\/\//.test(host)) return hostField.setError("Only the host name or IP address, without http:// or a path.");
          if (!Number.isInteger(port) || port < 1 || port > 65535) return portField.setError("A port is a whole number from 1 to 65535.");
          Object.assign(payload, { hf_host: host, hf_port: port });
        }
        if (mode === "deeplit" && servicesReady === false) {
          servicesHint.show("Save the deeplit® Robotics services address and API key below first.", "danger");
          return;
        }
        saveButton.setBusy(true, "Saving");
        result.show("Saving the connection", "busy");
        try {
          const saved = await call("backend.config", payload, { timeoutMs: 20000 });
          const restart = Boolean(saved?.requires_restart);
          result.show(saved?.message || (restart ? "Saved. Restart the app to apply it." : "Saved."), restart ? "warning" : "success");
          if (saved && "backend_connection_state" in saved) publishStatus(saved);
          // Each connection has its own voices.
          fill(speechPart, () => Promise.all([getStatus(true), loadVoices()]), buildSpeech);
        } catch (error) {
          result.show(`Could not save the connection: ${describeError(error)}`, "danger");
        } finally {
          saveButton.setBusy(false);
        }
      },
      signal
    );

    statusWatchers.add(renderState);
    renderState(status);
    sync();
    return [state, h("div", { class: "settings__rule", role: "presentation" }), form];
  }

  function buildServices(config) {
    const urlInput = input({ type: "url", value: config?.url || "", placeholder: "https://…", name: "services_url" });
    const keyInput = input({ type: "password", name: "services_api_key", autocomplete: "off" });
    const urlField = field("Address", urlInput, { hint: "Starts with https://." });
    const keyField = field("API key", keyInput);
    const saveButton = button("Save", { type: "submit" });
    const checkButton = button("Check connection", { variant: "ghost", icon: "refresh", onClick: check });
    const result = notice();

    function render(next) {
      servicesReady = Boolean(next?.ready);
      urlInput.value = next?.url || "";
      keyInput.value = "";
      keyInput.placeholder = next?.has_api_key ? "Saved. Leave empty to keep it" : "API key";
      servicesBadge.replaceChildren(
        next?.ready
          ? chip("Set up", { tone: "success", icon: "check" })
          : chip(next?.url || next?.has_api_key ? "Incomplete" : "Not set up", { tone: "neutral" })
      );
      syncConnection();
    }

    async function save(event) {
      event.preventDefault();
      urlField.setError("");
      keyField.setError("");
      const changes = {};
      const url = urlInput.value.trim();
      const key = keyInput.value.trim();
      if (url && url !== (config?.url || "")) {
        if (!url.startsWith("https://")) return urlField.setError("The address must start with https://.");
        changes.url = url;
      }
      if (key) {
        if (key.length < 24) return keyField.setError("That key is too short. Paste the whole key.");
        changes.api_key = key;
      }
      if (!Object.keys(changes).length) return result.show("Nothing changed to save.", "info");
      saveButton.setBusy(true, "Saving");
      result.show("Saving", "busy");
      try {
        config = await call("services.set_config", changes, { timeoutMs: 20000 });
        render(config);
        result.show("Saved.", "success");
      } catch (error) {
        result.show(`Could not save: ${describeError(error)}`, "danger");
      } finally {
        saveButton.setBusy(false);
      }
    }

    async function check() {
      checkButton.setBusy(true, "Checking");
      result.show("Asking the services", "busy");
      try {
        await call("services.check", {}, { timeoutMs: 20000 });
        result.show("Connected. The services answer with this address and key.", "success");
      } catch (error) {
        const text = error?.reason === "not_configured" ? "Save the address and API key first." : describeError(error);
        result.show(`Not connected: ${text}`, "danger");
      } finally {
        checkButton.setBusy(false);
      }
    }

    render(config);
    const form = h("form", { class: "settings__form", novalidate: true }, urlField, keyField, actions(saveButton, checkButton));
    on(form, "submit", save, signal);
    return [form, result];
  }

  async function loadVoices() {
    const [voices, current] = await Promise.all([
      call("voices.list").catch(() => []),
      call("voices.current").catch(() => ({})),
    ]);
    return { voices: Array.isArray(voices) ? voices : [], current: current?.voice || "" };
  }

  function buildSpeech([status, { voices, current }]) {
    /* Voice */
    const voiceSelect = select(voices.length ? voices : [{ value: "", label: "No voices available" }], { value: voices.includes(current) ? current : undefined });
    voiceSelect.control.disabled = !voices.length;
    const applyButton = button("Apply", { onClick: () => runVoice("voices.apply", "Applying", "Voice applied until the personality changes.") });
    const keepButton = button("Save for personality", {
      variant: "ghost",
      onClick: () => runVoice("voices.save", "Saving", "Voice saved for this personality."),
    });
    applyButton.disabled = keepButton.disabled = !voices.length;
    const voiceResult = notice(voices.length ? "" : "Voices are not available right now. Check the connection.", "warning");
    const voiceField = field("Voice", voiceSelect, {
      hint: "Apply changes it until the personality changes; Save keeps it as this personality's own voice.",
    });

    async function runVoice(method, busyWord, done) {
      const voice = voiceSelect.control.value;
      if (!voice) return;
      const target = method === "voices.apply" ? applyButton : keepButton;
      target.setBusy(true, busyWord);
      voiceSelect.control.disabled = true;
      voiceResult.show(`${busyWord} the voice`, "busy");
      try {
        const result = await call(method, { voice }, { timeoutMs: 20000 });
        voiceResult.show(result?.status && typeof result.status === "string" ? result.status : done, "success");
      } catch (error) {
        voiceResult.show(`Could not change the voice: ${describeError(error)}`, "danger");
      } finally {
        target.setBusy(false);
        voiceSelect.control.disabled = false;
      }
    }

    /* Speech detection, barge-in: saved at once; the conversation reconnects to apply them. */
    const speechResult = notice();
    const vad = toggle("Local speech detection", {
      description: "Detects speech on the robot, to pause the antennas and idle movement sooner.",
      checked: Boolean(status.local_vad_enabled),
      onChange: (next) => saveSpeech({ local_vad_enabled: next, local_barge_in_enabled: isOn(bargeIn) }),
    });
    const bargeIn = toggle("Local barge-in", {
      description: "Stops the robot's speech sooner when you talk over it. Needs local speech detection.",
      checked: Boolean(status.local_barge_in_enabled),
      onChange: (next) => saveSpeech({ local_vad_enabled: isOn(vad), local_barge_in_enabled: next }),
    });
    // After the switch's own click handling, which enables it again when its onChange settles.
    const syncBargeIn = () => setTimeout(() => bargeIn.setDisabled(!isOn(vad)), 0);
    syncBargeIn();

    async function saveSpeech(params) {
      speechResult.show("Saving", "busy");
      try {
        const result = await call("speech.config", params, { timeoutMs: 20000 });
        vad.set(result.local_vad_enabled);
        bargeIn.set(result.local_barge_in_enabled);
        const restart = Boolean(result.requires_restart && result.message);
        speechResult.show(result.message || "Saved.", restart ? "warning" : "success");
      } catch (error) {
        speechResult.show(`Could not save: ${describeError(error)}`, "danger");
        throw error;
      } finally {
        syncBargeIn();
      }
    }

    /* Memory */
    const memoryResult = notice();
    const memory = toggle("Memory", {
      description: "Reachy Mini keeps facts about the people it talks to, and what was said before. See them on the Memory page.",
      checked: Boolean(status.memory_enabled),
      onChange: async (next) => {
        memoryResult.show("Saving", "busy");
        try {
          const result = await call("memory.set_enabled", { enabled: next });
          memory.set(result.enabled);
          const later = result.applied_live === false ? " It applies from the next conversation." : "";
          memoryResult.show(`${result.enabled ? "Memory on." : "Memory off."}${later}`, "success");
        } catch (error) {
          memoryResult.show(`Could not save: ${describeError(error)}`, "danger");
          throw error;
        }
      },
    });

    return [
      h("div", { class: "settings__form" }, voiceField, actions(applyButton, keepButton), voiceResult),
      h("div", { class: "settings__rule", role: "presentation" }),
      h("div", { class: "settings__switches" }, vad, bargeIn),
      speechResult,
      h("div", { class: "settings__rule", role: "presentation" }),
      h("div", { class: "settings__switches" }, memory),
      memoryResult,
      h(
        "div",
        { class: "settings__link" },
        rows(
          row({
            lead: "vision",
            title: "Camera and vision",
            meta: "On the Vision page",
            href: "#/vision",
            trailing: icon("chevron-right", { size: 18 }),
          })
        )
      ),
    ];
  }

  function buildMovement(status) {
    const result = notice();
    let savedLevel = GESTURE_LEVELS.some((l) => l.value === status.gestures_level) ? status.gestures_level : "when_sure";
    const levelSelect = select(GESTURE_LEVELS, { value: savedLevel });
    const levelField = field("How often", levelSelect, { hint: hintFor(savedLevel) });
    const levelHint = levelField.querySelector(".field__hint");
    levelSelect.control.disabled = !status.gestures_enabled;

    const gestures = toggle("Gestures while talking", {
      description:
        "Plays a short emotion that fits what the robot says and hears. The first time, a 118 MB model downloads after the next reply.",
      checked: Boolean(status.gestures_enabled),
      onChange: async (next) => {
        result.show("Saving", "busy");
        try {
          const saved = await call("gestures.set_enabled", { enabled: next });
          gestures.set(saved.enabled);
          levelSelect.control.disabled = !saved.enabled;
          result.show(saved.enabled ? "Gestures on." : "Gestures off.", "success");
        } catch (error) {
          result.show(`Could not save: ${describeError(error)}`, "danger");
          throw error;
        }
      },
    });

    on(
      levelSelect.control,
      "change",
      async () => {
        const wanted = levelSelect.control.value;
        levelHint.textContent = hintFor(wanted);
        levelSelect.control.disabled = true;
        result.show("Saving", "busy");
        try {
          const saved = await call("gestures.set_level", { level: wanted });
          savedLevel = saved.level;
          result.show(`Saved: ${labelFor(savedLevel).toLowerCase()}.`, "success");
        } catch (error) {
          result.show(`Could not save: ${describeError(error)}`, "danger");
        } finally {
          levelSelect.control.value = savedLevel;
          levelHint.textContent = hintFor(savedLevel);
          levelSelect.control.disabled = !isOn(gestures);
        }
      },
      signal
    );

    return [h("div", { class: "settings__switches" }, gestures), h("div", { class: "settings__form" }, levelField, result)];
  }

  function buildStartup(config) {
    // The address to open this page at in a browser: where it is open now, unless that is the robot itself.
    const local = ["0.0.0.0", "localhost", "127.0.0.1"].includes(location.hostname);
    const address = local ? "http://reachy-mini.local:7860" : location.origin;
    const result = notice();
    const startup = toggle("Start deeplit® Robotics with the robot", {
      description:
        "Starts when the robot wakes up, and when you touch an antenna while no app runs. No Reachy Mini app needed, " +
        "and better closed: while it is open the robot streams video and sound to it, about 40% of its processor.",
      checked: Boolean(config?.enabled),
      disabled: !config?.available,
      onChange: async (next) => {
        result.show("Asking the robot", "busy");
        try {
          render(await call("startup.set_enabled", { enabled: next }, { timeoutMs: 20000 }));
        } catch (error) {
          result.show(`Could not change it: ${describeError(error)}`, "danger");
          throw error;
        }
      },
    });

    const note = h(
      "p",
      { class: "settings__note" },
      "Then open this page in a browser at ",
      h("a", { href: address, class: "mono" }, address.replace(/^https?:\/\//, "")),
      "."
    );

    function render(next) {
      startup.set(Boolean(next?.enabled));
      note.hidden = !next?.available;
      if (!next?.available) {
        setTimeout(() => startup.setDisabled(true), 0);
        result.show("This robot's software cannot start an app by itself yet. Update the robot first.", "warning");
      } else if (next.enabled) {
        result.show("On. The robot starts this app by itself.", "success");
      } else if (next.startup_app) {
        result.show(`The robot starts ${personalityName(next.startup_app)} by itself now. Switch on to start this app instead.`, "info");
      } else {
        result.show("Off. Start the app from the Reachy Mini app.", "info");
      }
    }
    render(config);

    return [
      h("div", { class: "settings__switches" }, startup),
      result,
      note,
    ];
  }

  function buildAppearance() {
    const theme = segmented(
      [
        { value: "system", label: "Auto", icon: "monitor" },
        { value: "dark", label: "Dark", icon: "moon" },
        { value: "light", label: "Light", icon: "sun" },
      ],
      { value: themeChoice.get(), label: "Theme", onChange: setTheme }
    );
    themeChoice.watch((choice) => theme.set(choice), signal);
    let showing = false;
    try {
      showing = localStorage.getItem(SHOW_TIMINGS_KEY) === "1";
    } catch {
      // private windows: off
    }
    const timings = toggle("Show each reply's timings", {
      description: "Adds the robot's timing breakdown under each reply in the conversation on Talk.",
      checked: showing,
      onChange: (next) => {
        try {
          localStorage.setItem(SHOW_TIMINGS_KEY, next ? "1" : "0");
        } catch {
          throw new Error("This browser does not keep settings.");
        }
      },
    });
    return [
      h(
        "div",
        { class: "settings__theme" },
        h("div", { class: "toggle-row__text" }, h("span", { class: "toggle-row__title" }, "Theme"), h("span", { class: "toggle-row__desc" }, "Auto follows this device.")),
        theme
      ),
      h("div", { class: "settings__rule", role: "presentation" }),
      h("div", { class: "settings__switches" }, timings),
    ];
  }

  function buildAbout(status) {
    const list = h("div", { class: "settings__body" });
    const app = installRow();
    function render(next) {
      list.replaceChildren(
        ...[
          facts([
            ["Version", next.app_version ? h("span", {}, "deeplit® Robotics ", h("span", { class: "mono" }, next.app_version)) : "Unknown"],
            ["Accessory reader", readerState(next)],
            ["App on this device", app],
          ]),
          next.nfc_error ? notice(`Reachy Mini could not check its accessory reader. If the NFC add-on is fitted, restart the robot and open this page again. (${next.nfc_error})`, "warning") : null,
        ].filter(Boolean)
      );
    }
    statusWatchers.add(render);
    render(status);
    return list;
  }

  /** Installing the app: the browser's own offer where it makes one, else how to do it on this device. */
  function installRow() {
    const el = h("div", { class: "settings__install" });
    const HOW = {
      installed: "Installed. It opens from its own icon.",
      ios: "On iPhone or iPad: Share, then Add to Home Screen.",
      insecure: "On a phone: the browser menu, then Add to Home screen. Computers install apps only from a secure (https) address.",
      unsupported: "Use the browser menu: Install app, or Add to Home screen.",
    };
    installState.watch((state) => {
      if (state === "ready") {
        const offer = button("Install app", {
          variant: "secondary",
          size: "sm",
          icon: "download",
          onClick: async () => {
            offer.setBusy(true);
            await install().catch(() => false);
          },
        });
        el.replaceChildren(offer);
      } else {
        el.replaceChildren(h("span", { class: "settings__install-text" }, HOW[state] || HOW.unsupported));
      }
    }, signal);
    return el;
  }

  /** No add-on fitted is a robot's ordinary state, so it stays grey and links to what the feature needs. */
  function readerState(status) {
    if (status.nfc_connected) return statusDot("Connected", "success");
    if (status.nfc_enabled === false) return statusDot("Turned off", "neutral");
    return h(
      "span",
      { class: "settings__reader" },
      statusDot(status.nfc_supported ? "Not connected" : "Not installed on this robot", "neutral"),
      h("a", { href: "#/accessory" }, "What it needs")
    );
  }

  /* The in-page index (wide screens): buttons, since the address bar's # belongs to the router. */
  function buildIndex() {
    const list = h(
      "ol",
      { class: "settings__index-list", role: "list" },
      SECTIONS.map(([id, label]) =>
        h(
          "li",
          {},
          h(
            "button",
            {
              type: "button",
              class: "settings__index-link",
              dataset: { target: id },
              onClick: () => {
                const target = targets[id];
                if (!target) return;
                const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
                target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
              },
            },
            label
          )
        )
      )
    );
    return h("nav", { class: "settings__index", "aria-label": "Settings sections" }, list);
  }

  /** The current section: the last one whose top has passed a line under the header (the last one at the bottom). */
  function watchIndex() {
    markCurrent();
  }
  function markCurrent() {
    const line = 140;
    const atBottom = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4;
    let currentId = null;
    for (const [id] of SECTIONS) {
      const el = targets[id];
      if (!el?.isConnected) continue;
      if (!currentId || el.getBoundingClientRect().top <= line || atBottom) currentId = id;
    }
    for (const link of index.querySelectorAll(".settings__index-link")) {
      if (link.dataset.target === currentId) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    }
  }
  let frame = 0;
  on(
    window,
    "scroll",
    () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(markCurrent);
    },
    signal,
    { passive: true }
  );

  function hintFor(level) {
    return GESTURE_LEVELS.find((l) => l.value === level)?.hint || "";
  }
  function labelFor(level) {
    return GESTURE_LEVELS.find((l) => l.value === level)?.label || level;
  }
}
