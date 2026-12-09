/**
 * Talk: the robot's presence. Concentric rings breathe with the real voice level of whoever is speaking
 * (conversation.level, 15 times a second); the core is the microphone switch; the words arrive beside it.
 * Audio runs on the robot: this page only shows it and mutes or unmutes the robot's microphone.
 */

import { WIDE_SCREEN, h, useStyle } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { call, connection, describeError, listen } from "../core/rpc.js";
import { accessory, accessoryChange, personality, refreshPersonality } from "../core/robot.js";
import { avatarFor, ms, personalityName } from "../core/format.js";
import { button, iconButton } from "../ui/controls.js";
import { confirm, openSheet, toast } from "../ui/overlay.js";
import { avatar, chip } from "../ui/layout.js";

/** Pollen's key, so a choice made in either page carries over: "1" shows each reply's timings. */
export const SHOW_TIMINGS_KEY = "reachy-mini-conversation.show-latencies";

const WORDS = Object.freeze({
  connecting: ["Connecting", "Waiting for the robot to answer."],
  ready: ["Ready", "Talk to Reachy Mini. Tap the circle to mute."],
  muted: ["Muted", "The robot cannot hear you. Tap the circle to listen again."],
  listening: ["Listening", "Go on, Reachy Mini is listening."],
  thinking: ["Thinking", "Working out what to say."],
  speaking: ["Speaking", "Talk over it to interrupt."],
  error: ["Not connected", "The robot is not answering."],
});

/** Backend activity reasons to presence states (as Pollen's page maps them); null keeps the current state. */
function stateFor(reason) {
  switch (reason) {
    case "user_speech_started":
    case "user_transcription_delta":
      return "listening";
    case "user_speech_stopped":
    case "user_transcription_completed":
    case "response_created":
    case "tool_call_received":
    case "tool_result_ready":
      return "thinking";
    case "assistant_audio_delta":
      return "speaking";
    case "assistant_transcript_done":
      return "ready";
    default:
      return null;
  }
}

// No explicit idle event exists: a live state with no new activity for this long falls back to ready.
const IDLE_AFTER_MS = 1600;
// Voice levels arrive at about 15 Hz; silence this long brings the rings to rest.
const LEVEL_REST_MS = 260;
const TIMINGS = Object.freeze([
  ["vad_decision_ms", "End of speech decided"],
  ["smart_status", "Smart turn"],
  ["stt_ms", "Transcription"],
  ["llm_ms", "Reply written"],
  ["tts_ttfa_ms", "First sound"],
  ["hold_ms", "Held before speaking"],
]);

export async function mount({ root, signal, navigate }) {
  await useStyle("/static/deeplit_robotics/pages/talk.css");

  let muted = false;
  let micKnown = false;
  let state = "connecting";
  let idleTimer = 0;

  /* Presence */
  const core = h(
    "button",
    { type: "button", class: "presence__core", "aria-pressed": "false", "aria-label": "Microphone", disabled: true },
    icon("mic", { size: 34, className: "presence__mic" }),
    icon("mic-off", { size: 34, className: "presence__mic-off" })
  );
  const presence = h(
    "div",
    { class: "presence", dataset: { state } },
    h("div", { class: "presence__halo", "aria-hidden": "true" }),
    h("div", { class: "presence__ring presence__ring--3", "aria-hidden": "true" }),
    h("div", { class: "presence__ring presence__ring--2", "aria-hidden": "true" }),
    h("div", { class: "presence__ring presence__ring--1", "aria-hidden": "true" }),
    h("div", { class: "presence__orbit", "aria-hidden": "true" }),
    core
  );
  const stateWord = h("p", { class: "talk__state" });
  const stateLine = h("p", { class: "talk__line" });
  const status = h("div", { class: "talk__status", role: "status", "aria-live": "polite" }, stateWord, stateLine);

  /* Personality */
  const personaAvatar = avatar(avatarFor("default"), { size: 44 });
  const personaName = h("span", { class: "persona__name" }, "…");
  const makeDefault = button("Make default", { variant: "ghost", size: "sm", icon: "star", onClick: onMakeDefault });
  makeDefault.hidden = true;
  const persona = h(
    "div",
    { class: "persona" },
    h(
      "a",
      { class: "persona__link", href: "#/personalities", "aria-label": "Personality: change" },
      personaAvatar,
      h("span", { class: "persona__text" }, h("span", { class: "persona__label" }, "Personality"), personaName),
      icon("chevron-right", { size: 18, className: "persona__chevron" })
    ),
    makeDefault
  );

  /* Conversation log: one element, shown in the side column on wide screens and in a sheet on a phone. */
  const showTimings = localStorage.getItem(SHOW_TIMINGS_KEY) === "1";
  const logList = h("ol", { class: "log__list", role: "log", "aria-label": "Conversation" });
  const logEmpty = h(
    "div",
    { class: "log__empty" },
    h("p", { class: "log__empty-title" }, "Nothing said yet"),
    h("p", {}, "Say hello to Reachy Mini. What you both say appears here, word for word.")
  );
  const clearButton = iconButton("trash", "Clear the conversation", { variant: "ghost", size: 18, onClick: onClear });
  const log = h(
    "section",
    { class: "log", "aria-labelledby": "log-title" },
    h("header", { class: "log__head" }, h("h2", { id: "log-title", class: "log__title" }, "Conversation"), clearButton),
    h("div", { class: "log__scroll" }, logEmpty, logList)
  );
  const logHome = h("aside", { class: "talk__log" }, log);

  /* Bottom bar (phone) */
  const languageButton = h(
    "button",
    { type: "button", class: "pill-button", onClick: openLanguages, "aria-haspopup": "dialog", disabled: true },
    icon("globe", { size: 18 }),
    h("span", { class: "pill-button__text" }, "Language")
  );
  const logButton = h(
    "button",
    { type: "button", class: "pill-button talk__log-button", onClick: openLog, "aria-haspopup": "dialog" },
    icon("talk", { size: 18 }),
    h("span", { class: "pill-button__text" }, "Conversation"),
    h("span", { class: "pill-button__badge", hidden: true })
  );
  const latest = h("div", { class: "talk__latest", "aria-hidden": "true" });

  root.append(
    h(
      "div",
      { class: "talk" },
      h(
        "div",
        { class: "talk__stage" },
        persona,
        h("div", { class: "talk__presence" }, presence),
        status,
        latest,
        h("div", { class: "talk__bar" }, languageButton, logButton)
      ),
      logHome
    )
  );

  /* Wiring */
  core.addEventListener("click", toggleMic);
  setState("connecting");

  personality.watch((value) => {
    if (!value) return;
    personaName.textContent = personalityName(value.current);
    personaAvatar.querySelector("img").src = avatarFor(value.current);
    makeDefault.hidden = value.locked || value.current === value.startup;
  }, signal);

  let lastAccessory = accessory.get();
  accessory.watch((next) => {
    const message = accessoryChange(lastAccessory, next);
    lastAccessory = next;
    if (message) toast(message, { icon: "accessory" });
  }, signal);

  connection.watch((value) => {
    if (value === "online") void sync();
    else setState(value === "offline" ? "error" : "connecting");
  }, signal);

  listen("conversation.activity", ({ reason }) => {
    if (muted || !micKnown) return;
    const next = stateFor((reason || "").trim());
    if (next) setState(next);
  }, signal);

  /* Voice levels drive the rings: written onto the four elements that move, once a frame at most, and only when the
     change is big enough to see (a level arrives 15 times a second while anyone talks). */
  const movers = [...presence.querySelectorAll(".presence__halo, .presence__ring")];
  const levels = { user: 0, robot: 0 };
  const shown = { user: 0, robot: 0 };
  let frame = 0;
  let restTimer = 0;
  function paintLevels() {
    frame = 0;
    for (const role of ["user", "robot"]) {
      if (Math.abs(levels[role] - shown[role]) < 0.01) continue;
      shown[role] = levels[role];
      const value = levels[role].toFixed(2);
      for (const el of movers) el.style.setProperty(`--${role}`, value);
    }
  }
  function setLevel(role, value) {
    levels[role] = value;
    if (!frame) frame = requestAnimationFrame(paintLevels);
  }
  listen("conversation.level", ({ role, rms }) => {
    setLevel(role === "assistant" ? "robot" : "user", Math.max(0, Math.min(1, Number(rms) || 0)));
    clearTimeout(restTimer);
    restTimer = setTimeout(() => {
      setLevel("robot", 0);
      setLevel("user", 0);
    }, LEVEL_REST_MS);
  }, signal);
  signal.addEventListener("abort", () => cancelAnimationFrame(frame), { once: true });

  /* Transcript */
  let lastSeq = 0;
  let partial = null;
  let unread = 0;
  let buffered = [];
  const handlers = {
    "conversation.transcript": onTranscript,
    "conversation.latency": onLatency,
    "conversation.cleared": onCleared,
  };
  for (const [method, handler] of Object.entries(handlers)) {
    listen(method, (params) => (buffered ? buffered.push([handler, params]) : apply(handler, params)), signal);
  }
  call("conversation.history", {}, { waitMs: 60000 })
    .then(({ events = [] }) => {
      for (const { method, params } of events) if (handlers[method]) apply(handlers[method], params);
    })
    .catch(() => {})
    .finally(() => {
      const pending = buffered;
      buffered = null;
      for (const [handler, params] of pending) apply(handler, params);
    });

  signal.addEventListener("abort", () => {
    clearTimeout(idleTimer);
    clearTimeout(restTimer);
  });

  async function sync() {
    try {
      const mic = await call("conversation.mic", {});
      muted = Boolean(mic?.muted);
      micKnown = true;
      core.disabled = false;
      setState(muted ? "muted" : "ready");
    } catch {
      setState("error");
    }
    void refreshLanguage();
  }

  function setState(next) {
    clearTimeout(idleTimer);
    if (["listening", "thinking", "speaking"].includes(next)) {
      idleTimer = setTimeout(() => setState(muted ? "muted" : "ready"), IDLE_AFTER_MS);
    }
    if (next === state && stateWord.textContent) return;
    state = next;
    presence.dataset.state = next;
    const [word, line] = WORDS[next];
    stateWord.textContent = word;
    stateLine.textContent = line;
    core.setAttribute("aria-pressed", String(!muted));
    core.setAttribute("aria-label", muted ? "Unmute the robot's microphone" : "Mute the robot's microphone");
  }

  async function toggleMic() {
    if (!micKnown) return;
    core.disabled = true;
    try {
      const result = await call("conversation.mic", { muted: !muted });
      muted = Boolean(result?.muted);
      setState(muted ? "muted" : "ready");
    } catch (error) {
      toast(`Could not switch the microphone: ${describeError(error)}`, { tone: "danger" });
    } finally {
      core.disabled = false;
    }
  }

  async function onMakeDefault() {
    const current = personality.get()?.current;
    if (!current) return;
    makeDefault.setBusy(true, "Saving");
    try {
      await call("personalities.apply", { name: current, persist: true, force: false });
      await refreshPersonality();
      toast(`${personalityName(current)} now starts with the robot.`, { tone: "success" });
    } catch (error) {
      toast(`Could not save it: ${describeError(error)}`, { tone: "danger" });
    } finally {
      makeDefault.setBusy(false);
    }
  }

  /* Language */
  let language = null;
  async function refreshLanguage() {
    try {
      language = await call("language.get");
    } catch {
      return;
    }
    const current = choiceFor(language.language);
    languageButton.disabled = false;
    languageButton.querySelector(".pill-button__text").textContent = current.native_name;
    languageButton.setAttribute("aria-label", `Conversation language: ${current.name}`);
  }
  function choiceFor(code) {
    if (code === "auto") return { code: "auto", name: "Detect automatically", native_name: "Auto" };
    return language.choices.find((choice) => choice.code === code) || { code, name: code.toUpperCase(), native_name: code.toUpperCase() };
  }
  function openLanguages() {
    if (!language) return;
    let scope = language.profile_language ? "profile" : "all";
    const who = personalityName(language.profile);
    const scopeGroup = h(
      "div",
      { class: "lang__scope", role: "radiogroup", "aria-label": "Save for" },
      ["profile", "all"].map((value) =>
        h(
          "label",
          { class: "lang__scope-option" },
          h("input", { type: "radio", name: "lang-scope", value, checked: scope === value, onChange: () => (scope = value) }),
          h("span", {}, value === "profile" ? `${who} only` : "Every personality")
        )
      )
    );
    const options = [{ code: "auto", name: "Detect automatically", native_name: "Auto" }, ...language.choices];
    const list = h(
      "div",
      { class: "lang__list", role: "listbox", "aria-label": "Language" },
      options.map((choice) =>
        h(
          "button",
          {
            type: "button",
            class: "lang__option",
            role: "option",
            "aria-selected": String(choice.code === language.language),
            onClick: () => choose(choice.code),
          },
          h("span", { class: "lang__native", lang: choice.code === "auto" ? null : choice.code }, choice.native_name),
          h("span", { class: "lang__name" }, choice.code === "auto" ? "" : choice.name),
          choice.code === language.language ? icon("check", { size: 18 }) : null
        )
      )
    );
    const sheet = openSheet({
      title: "Conversation language",
      description: "The language Reachy Mini listens for and speaks.",
      content: h("div", { class: "lang" }, h("p", { class: "lang__scope-label" }, "Save for"), scopeGroup, list),
      signal,
    });
    queueMicrotask(() => list.querySelector('[aria-selected="true"]')?.focus());
    async function choose(code) {
      try {
        language = await call("language.set", { language: code, scope });
        sheet.close();
        toast(language.message || "Language saved.", { tone: "success" });
        void refreshLanguage();
      } catch (error) {
        toast(`Could not change the language: ${describeError(error)}`, { tone: "danger" });
      }
    }
  }

  /* Conversation log */
  function apply(handler, params) {
    if (params?.seq != null) {
      if (params.seq <= lastSeq) return;
      lastSeq = params.seq;
    }
    handler(params || {});
  }

  function stickToBottom(mutate) {
    const scroller = log.querySelector(".log__scroll");
    const atBottom = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 32;
    mutate();
    logEmpty.hidden = logList.childElementCount > 0;
    if (atBottom) scroller.scrollTop = scroller.scrollHeight;
  }

  function line(role, text, final, speaker, reason) {
    const who = role === "user" ? speaker || "You" : "Reachy Mini";
    return h(
      "li",
      { class: ["log__row", `log__row--${role}`, !final && "is-partial"] },
      h(
        "span",
        { class: "log__who" },
        who,
        role === "user" && !speaker && reason ? h("span", { class: "log__reason", title: reason }, ` · ${reason}`) : null
      ),
      h("p", { class: "log__text" }, text)
    );
  }

  function onTranscript({ role, text, final, speaker, speaker_reason: reason }) {
    if (!text || (role !== "user" && role !== "assistant")) return;
    stickToBottom(() => {
      const row = line(role, text, final, speaker, reason);
      if (role === "user" && partial) {
        partial.replaceWith(row);
        partial = final ? null : row;
      } else {
        if (role === "assistant") partial = null;
        logList.append(row);
        if (role === "user" && !final) partial = row;
      }
    });
    showLatest();
    if (buffered === null && !logOpen && !wide.matches) {
      unread += 1;
      const badge = logButton.querySelector(".pill-button__badge");
      badge.hidden = false;
      badge.textContent = unread > 9 ? "9+" : String(unread);
    }
  }

  function onLatency(latency) {
    if (!showTimings) return;
    const status = { cancelled: "interrupted", failed: "failed", incomplete: "incomplete" }[latency.status];
    stickToBottom(() =>
      logList.append(
        h(
          "li",
          { class: "log__row log__row--timings" },
          h(
            "details",
            {},
            h("summary", {}, h("span", { class: "mono" }, ms(latency.e2e_ms)), " from your last word to its first", status ? chip(status, { tone: "warning" }) : null),
            h(
              "dl",
              { class: "log__timings" },
              TIMINGS.map(([key, label]) => [h("dt", {}, label), h("dd", { class: "mono" }, typeof latency[key] === "string" ? latency[key] : ms(latency[key]))])
            )
          )
        )
      )
    );
  }

  function onCleared() {
    partial = null;
    logList.replaceChildren();
    logEmpty.hidden = false;
    latest.replaceChildren();
  }

  function showLatest() {
    const rows = [...logList.querySelectorAll(".log__row--user, .log__row--assistant")].slice(-2);
    latest.replaceChildren(
      ...rows.map((row) =>
        h(
          "p",
          { class: ["latest__line", row.classList.contains("log__row--assistant") && "latest__line--robot"] },
          row.querySelector(".log__text").textContent
        )
      )
    );
  }

  async function onClear() {
    const ok = await confirm({
      title: "Clear this conversation?",
      message: "The saved turns and their summary are deleted, and the conversation starts over. Remembered facts are kept.",
      confirmLabel: "Clear conversation",
      danger: true,
      signal,
    });
    if (!ok) return;
    try {
      await call("memory.forget_conversation", {});
      toast("Conversation cleared.", { tone: "success" });
    } catch (error) {
      toast(`Could not clear it: ${describeError(error)}`, { tone: "danger" });
    }
  }

  /* Phone: the log opens in a sheet; it goes back to its column when the sheet closes. */
  const wide = matchMedia(WIDE_SCREEN);
  let logOpen = false;
  function openLog() {
    logOpen = true;
    unread = 0;
    logButton.querySelector(".pill-button__badge").hidden = true;
    const sheet = openSheet({ title: "Conversation", content: log, size: "lg", signal });
    log.classList.add("log--in-sheet");
    requestAnimationFrame(() => {
      const scroller = log.querySelector(".log__scroll");
      scroller.scrollTop = scroller.scrollHeight;
    });
    sheet.closed.then(() => {
      logOpen = false;
      log.classList.remove("log--in-sheet");
      logHome.append(log);
    });
  }
}
