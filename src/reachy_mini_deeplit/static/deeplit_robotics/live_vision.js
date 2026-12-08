/** Vision page: Deeplit Robotics vision on the robot's own board, what it sees now, and its debug log. */

import { describeError } from "../js/api.js";
import { h } from "../js/ui.js";
import { LIVE_VISION_LOG_URL, getLiveVision, getLiveVisionLog, setLiveVisionEnabled, setLiveVisionGlances } from "./api.js";
import { plural, setStatus } from "./ui.js";

const REFRESH_MS = 2000;

const STATES = Object.freeze({
  off: "Off.",
  starting: "Starting: loading the models.",
  running: "Looking.",
  camera_off: "Paused: the camera is switched off in the Reachy Mini app.",
  no_camera: "No camera frames: waiting for the robot's camera.",
  not_installed: "Not installed in this copy of the app (it comes with the robot's private Space).",
  error: "Stopped by an error.",
});

function describeState(config) {
  const text = STATES[config.state] || config.state;
  return config.error ? `${text} ${config.error}` : text;
}

function describeTimings(medianMs) {
  const names = { faces: "faces", yolo_640: "640 px", yolo_960: "960 px", grab: "frame", halve: "shrink" };
  const parts = Object.entries(names)
    .filter(([key]) => medianMs[key] != null)
    .map(([key, label]) => `${label} ${Math.round(medianMs[key])} ms`);
  return parts.length ? `Median time: ${parts.join(", ")}.` : "";
}

export async function mountLiveVisionView({ outlet, signal }) {
  const enabledInput = h("input", { type: "checkbox", name: "live_vision" });
  const glancesInput = h("input", { type: "checkbox", name: "vision_glances" });
  const status = h("p", { class: "settings-status", role: "status", "aria-live": "polite" });
  const stateLine = h("p", { class: "settings-hint" });
  const sceneLine = h("p", { class: "live-vision__scene" });
  const numbersLine = h("p", { class: "settings-hint" });
  const timingsLine = h("p", { class: "settings-hint" });
  const tracksBody = h("tbody");
  const downloadButton = h("button", { type: "button", class: "btn btn--secondary" }, "Download debug log");
  // The Reachy Mini app's window ignores the button's download; a new window goes to the browser, which saves it.
  const browserLink = h(
    "a",
    { class: "btn btn--secondary", href: LIVE_VISION_LOG_URL, target: "_blank", rel: "noopener" },
    "Open in browser"
  );

  outlet.replaceChildren(
    h(
      "section",
      { class: "view view--live-vision" },
      h(
        "header",
        { class: "view-header" },
        h("h1", { class: "view-title" }, "Vision"),
        h(
          "p",
          { class: "view-subtitle" },
          "The robot looks around with its own processor: people and objects, by direction. No picture leaves it."
        )
      ),
      h(
        "section",
        { class: "settings-section" },
        h("h2", { class: "settings-section-title" }, "Live vision"),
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
              h("strong", {}, "See the room"),
              h("span", { class: "settings-hint" }, "Off: the camera is used only when the model asks for a photo.")
            )
          ),
          h(
            "label",
            { class: "settings-toggle" },
            glancesInput,
            h(
              "span",
              {},
              h("strong", {}, "Glance at people who come in"),
              h(
                "span",
                { class: "settings-hint" },
                "A short look toward someone who appears, then back; never during a dance, an emotion or head tracking."
              )
            )
          ),
          h(
            "p",
            { class: "settings-hint" },
            "A personality sees only with live_vision ticked in its Tools. In a conversation the robot looks for faces once a second and for objects every 5 seconds, every " +
              "third time in more detail; when idle, less often. It uses about a quarter of one of its four cores."
          ),
          stateLine,
          status
        )
      ),
      h(
        "section",
        { class: "settings-section" },
        h("h2", { class: "settings-section-title" }, "What it sees"),
        h(
          "div",
          { class: "settings-form" },
          sceneLine,
          h(
            "div",
            { class: "speakers-recent" },
            h(
              "table",
              { class: "speakers-recent__table" },
              h("thead", {}, h("tr", {}, ...["What", "Where", "State", "Last seen"].map((title) => h("th", {}, title)))),
              tracksBody
            )
          ),
          numbersLine,
          timingsLine
        )
      ),
      h(
        "section",
        { class: "settings-section" },
        h("h2", { class: "settings-section-title" }, "Debug log"),
        h(
          "div",
          { class: "settings-form" },
          h(
            "p",
            { class: "settings-hint" },
            "What the models found in each frame of the last half hour, as directions and scores: no pictures. " +
              "It is kept in memory only, and helps tune the tracker. If the download does nothing (inside the " +
              "Reachy Mini app), use Open in browser."
          ),
          h("div", { class: "settings-actions" }, downloadButton, browserLink)
        )
      )
    )
  );

  function render(config) {
    enabledInput.checked = Boolean(config.enabled);
    enabledInput.disabled = !config.installed;
    glancesInput.checked = Boolean(config.glances);
    stateLine.textContent = describeState(config);
    sceneLine.textContent = config.line || (config.state === "running" ? "Nothing seen yet." : "");
    tracksBody.replaceChildren(
      ...(config.tracks.length
        ? config.tracks.map((track) =>
            h(
              "tr",
              {},
              h("td", {}, track.label),
              h("td", {}, track.where),
              h("td", {}, track.state === "out_of_view" ? "out of view" : "in view"),
              h("td", {}, `${Math.round(track.seen_s_ago)} s ago`)
            )
          )
        : [h("tr", {}, h("td", { colspan: "4" }, "Nothing yet."))])
    );
    numbersLine.textContent = config.frames
      ? `${plural(config.yolo_frames, "object frame")} and ${plural(config.face_frames, "face frame")} in ` +
        `${Math.round(config.running_s / 60)} min` +
        (config.cpu_percent == null ? "." : `; ${config.cpu_percent}% of one core over the last minute.`)
      : "";
    timingsLine.textContent = describeTimings(config.median_ms || {});
    downloadButton.disabled = !config.log_frames;
    browserLink.hidden = !config.log_frames;
  }

  async function refresh() {
    try {
      render(await getLiveVision());
    } catch (error) {
      setStatus(status, `Could not load live vision: ${describeError(error)}`, true);
    }
  }

  enabledInput.addEventListener("change", async () => {
    enabledInput.disabled = true;
    try {
      render(await setLiveVisionEnabled(enabledInput.checked));
      setStatus(status, enabledInput.checked ? "On." : "Off.");
    } catch (error) {
      enabledInput.checked = !enabledInput.checked;
      setStatus(status, `Failed: ${describeError(error)}`, true);
    } finally {
      enabledInput.disabled = false;
    }
  });

  glancesInput.addEventListener("change", async () => {
    try {
      render(await setLiveVisionGlances(glancesInput.checked));
      setStatus(status, glancesInput.checked ? "Glances on." : "Glances off.");
    } catch (error) {
      glancesInput.checked = !glancesInput.checked;
      setStatus(status, `Failed: ${describeError(error)}`, true);
    }
  });

  downloadButton.addEventListener("click", async () => {
    try {
      const { jsonl } = await getLiveVisionLog();
      const link = h("a", {
        href: URL.createObjectURL(new Blob([jsonl], { type: "application/x-ndjson" })),
        download: `live-vision-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.jsonl`,
      });
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    } catch (error) {
      setStatus(status, `Could not download the log: ${describeError(error)}`, true);
    }
  });

  await refresh();
  const timer = setInterval(refresh, REFRESH_MS);
  signal?.addEventListener("abort", () => clearInterval(timer), { once: true });
}
