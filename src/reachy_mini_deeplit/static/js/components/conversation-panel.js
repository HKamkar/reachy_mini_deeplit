/** Talk view sidebar: live transcript plus the backend's per-response timings.
 * Opened from the header's conversation button; starts from the app's history
 * of this run, so a page opened mid-conversation still shows earlier turns.
 * Timings show only when Settings turns them on (saved in this browser). */

import { describeError, forgetConversation, getConversationHistory, subscribe, untilReady } from "../api.js";
import { confirmDialog } from "./confirm-dialog.js";
import { SHOW_LATENCIES_KEY } from "../constants.js";
import { h } from "../ui.js";

const LATENCY_STAGES = Object.freeze([
  ["vad_decision_ms", "VAD end decision"],
  ["smart_status", "Smart Turn decision"],
  ["stt_ms", "Transcription"],
  ["llm_ms", "Response generation"],
  ["tts_ttfa_ms", "Voice synthesis to first audio"],
  ["hold_ms", "Hold time before response"],
]);

const STATUS_LABELS = Object.freeze({
  cancelled: "Interrupted",
  failed: "Failed",
  incomplete: "Incomplete",
});

// Within this distance of the bottom, new rows keep the list scrolled down.
const STICK_TO_BOTTOM_PX = 24;

/** Build the panel, driven by the header `toggle` button. Returns { root, dispose }. */
export function createConversationPanel({ toggle, signal }) {
  // Read once per Talk mount; a Settings change applies on return.
  const showLatencies = localStorage.getItem(SHOW_LATENCIES_KEY) === "1";
  let partialRow = null;
  let lastSeq = 0;
  // Live events that arrive before the history snapshot; null once it is rendered.
  let pending = [];

  const list = h("ol", {
    class: "talk-log__list",
    role: "log",
    "data-empty": "The conversation will show up here.",
  });
  const clearButton = h(
    "button",
    {
      type: "button",
      class: "talk-log__clear",
      title: "Clear the conversation",
      "aria-label": "Clear the conversation",
      html:
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" ' +
        'stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>',
    }
  );
  const clearError = h("p", { class: "talk-log__error", role: "status", hidden: true });
  const root = h(
    "aside",
    { id: "talk-log", class: "talk-log", "aria-label": "Conversation" },
    h("div", { class: "talk-log__head" }, h("h2", { class: "talk-log__title" }, "Conversation"), clearButton),
    clearError,
    list
  );
  clearButton.addEventListener("click", async () => {
    const confirmed = await confirmDialog({
      title: "Clear the conversation?",
      message:
        "The current personality forgets this conversation: its saved turns and their summary are deleted and the " +
        "conversation starts over. Facts it remembers stay (Memory page).",
      confirmLabel: "Clear",
      danger: true,
      signal,
    });
    if (!confirmed) return;
    clearButton.disabled = true;
    clearError.hidden = true;
    try {
      // The app clears every open panel (conversation.cleared) once the conversation is gone.
      await forgetConversation();
    } catch (error) {
      clearError.textContent = `Could not clear: ${describeError(error)}`;
      clearError.hidden = false;
    } finally {
      clearButton.disabled = false;
    }
  });
  const onToggle = () => setOpen(root.hidden);
  toggle.addEventListener("click", onToggle);
  toggle.hidden = false;
  setOpen(false);

  const renderers = {
    "conversation.transcript": onTranscript,
    "conversation.latency": onLatency,
    // Another personality took over: its own conversation follows.
    "conversation.cleared": onCleared,
  };
  const unsubscribers = Object.entries(renderers).map(([method, render]) =>
    subscribe(method, (params) => (pending ? pending.push([render, params]) : apply(render, params)))
  );
  // Retried: the desktop app can load this page before the app has mounted /rpc.
  untilReady(getConversationHistory, signal)
    .then(({ events }) => {
      for (const { method, params } of events) apply(renderers[method], params);
    })
    .catch((error) => {
      if (!signal.aborted) console.warn("Failed to load the conversation history", error);
    })
    .finally(() => {
      const buffered = pending;
      pending = null;
      // Buffered partials may predate a final transcript the snapshot already holds.
      for (const [render, params] of buffered) if (params.seq != null) apply(render, params);
    });

  function apply(render, params) {
    if (params.seq != null) {
      if (params.seq <= lastSeq) return;
      lastSeq = params.seq;
    }
    render(params);
  }

  function setOpen(open) {
    root.hidden = !open;
    toggle.classList.toggle("is-active", open);
    toggle.classList.remove("has-unread");
    toggle.setAttribute("aria-expanded", String(open));
    toggle.setAttribute("aria-label", open ? "Hide conversation" : "Show conversation");
    if (open) list.scrollTop = list.scrollHeight;
  }

  function keepScrolledDown(mutate) {
    const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight <= STICK_TO_BOTTOM_PX;
    mutate();
    if (root.hidden) toggle.classList.add("has-unread");
    else if (atBottom) list.scrollTop = list.scrollHeight;
  }

  function onCleared() {
    partialRow = null;
    list.replaceChildren();
  }

  function speakerLabel(speaker, reason) {
    if (speaker) return h("span", { class: "talk-log__speaker", dir: "auto" }, speaker);
    if (reason) return h("span", { class: "talk-log__speaker talk-log__speaker--unknown" }, `? ${reason}`);
    return "";
  }

  function onTranscript({ role, text, final, speaker, speaker_reason: reason }) {
    if (!text || (role !== "user" && role !== "assistant")) return;
    keepScrolledDown(() => {
      if (role === "user" && partialRow) {
        partialRow.replaceChildren(speakerLabel(speaker, reason), text);
        partialRow.classList.toggle("is-partial", !final);
        if (final) partialRow = null;
        return;
      }
      // A user partial still open when the robot answers never got a final transcript.
      if (role === "assistant") partialRow = null;
      const row = h(
        "li",
        { class: ["talk-log__row", `talk-log__row--${role}`, !final && "is-partial"], dir: "auto" },
        speakerLabel(speaker, reason),
        text
      );
      if (role === "user" && !final) partialRow = row;
      list.append(row);
    });
  }

  function onLatency(latency) {
    if (!showLatencies) return;
    const status = STATUS_LABELS[latency.status];
    const summary = `End-to-end ${formatMs(latency.e2e_ms)}${status ? ` · ${status}` : ""}`;
    keepScrolledDown(() => {
      list.append(
        h(
          "li",
          { class: "talk-log__row talk-log__row--timings" },
          h(
            "details",
            { class: "talk-log__timings" },
            h("summary", {}, summary),
            h(
              "dl",
              {},
              LATENCY_STAGES.map(([key, label]) => [
                h("dt", {}, label),
                h("dd", {}, typeof latency[key] === "string" ? latency[key] : formatMs(latency[key])),
              ])
            )
          )
        )
      );
    });
  }

  return {
    root,
    dispose() {
      for (const unsubscribe of unsubscribers) unsubscribe();
      toggle.removeEventListener("click", onToggle);
      toggle.classList.remove("is-active", "has-unread");
      toggle.hidden = true;
    },
  };
}

function formatMs(ms) {
  return typeof ms === "number" ? `${ms} ms` : "n/a";
}
