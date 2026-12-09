/**
 * Vision: the one place for seeing. The camera switch, Live vision on the robot's own board, which personalities may
 * see, the field (a top-down view around the robot with what it tracks), glances, and the numbers and debug log.
 * No picture leaves the robot: the page gets directions and labels only.
 */

import { h, replace, s, uid, useStyle } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { call, describeError } from "../core/rpc.js";
import { ago, avatarFor, personalityName, plural } from "../core/format.js";
import { button, toggle } from "../ui/controls.js";
import { toast } from "../ui/overlay.js";
import { actions, avatar, chip, empty, facts, notice, pageHeader, row, rows, section, skeleton, split } from "../ui/layout.js";

/** How often the page asks what the robot sees while it is open and visible (the old page's pace). */
const REFRESH_MS = 2000;
/** Slower while nothing is running: only the state can change. */
const IDLE_REFRESH_MS = 5000;
const SWITCH_TIMEOUT_MS = 20000;
const LOG_URL = "/deeplit_robotics/live_vision.jsonl";
const TOOL = "live_vision";

/** The field's geometry, in SVG units around the robot at 0,0. */
const OUTER = 100;
const RINGS = Object.freeze({ close: 40, mid: 70, far: 100 });
/** Half the camera's view, until the robot says how wide it is (the wedge follows the head). */
const HALF_VIEW = 50;
/** How long a glance line stays on the map. */
const GLANCE_SHOW_MS = 1800;

const STATES = Object.freeze({
  off: { chip: ["Off", "neutral"], title: "Live vision is off", text: "Turn on See the room to watch who and what is around Reachy Mini." },
  starting: { chip: ["Starting", "warning"], title: "Starting", text: "Loading the models. This takes a few seconds." },
  running: { chip: ["Looking", "accent"], title: "Looking", text: "" },
  camera_off: { chip: ["Paused", "warning"], title: "Paused: the camera is off", text: "Turn the camera on and Live vision carries on by itself." },
  no_camera: { chip: ["No frames", "warning"], title: "Waiting for the camera", text: "No camera frames are arriving yet. Live vision starts looking as soon as they do." },
  not_installed: {
    chip: ["Not installed", "purple"],
    title: "Not installed here",
    text: "Live vision comes with the robot's private Space. This copy of the app runs without it; the camera still takes a photo when a personality asks for one.",
  },
  error: { chip: ["Stopped", "danger"], title: "Stopped by an error", text: "Turn Live vision off and on again to retry." },
});

const TIMINGS = Object.freeze([
  ["grab", "Frame grab"],
  ["halve", "Shrink"],
  ["faces", "Faces"],
  ["yolo_640", "Objects, 640 px"],
  ["yolo_960", "Objects, 960 px"],
]);

const REASONS = Object.freeze({
  camera_forced_off: "The camera was turned off when the app started (--no-camera), so it cannot be turned on here.",
  profile_locked: "Tool editing is locked on this robot.",
});

function explain(error) {
  return REASONS[error?.reason] || describeError(error);
}

function isPerson(track) {
  return track.label === "person" || track.label === "face";
}

function wrap(degrees) {
  return ((((degrees + 180) % 360) + 360) % 360) - 180;
}

/** "+30°" left, "-30°" right: the robot's own convention (positive is to the left). */
function degrees(value) {
  if (typeof value !== "number") return "n/a";
  const rounded = Math.round(value);
  return `${rounded > 0 ? "+" : rounded < 0 ? "−" : ""}${Math.abs(rounded)}°`;
}

function capitalize(text) {
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : "";
}

export async function mount({ root, signal }) {
  await useStyle("/static/deeplit_robotics/pages/vision.css");

  let config = null;
  let camera = null;
  let pollTimer = 0;
  let polling = false;

  /* Camera */
  const cameraNotice = notice();
  const cameraToggle = toggle("Use the camera", {
    description: "Lets Reachy Mini look: for a photo when a personality asks, and for Live vision. Off, it cannot see at all.",
    onChange: setCamera,
    disabled: true,
  });
  const cameraSection = section("Camera", { id: "vision-camera" }, cameraToggle, cameraNotice);

  /* Live vision */
  const liveReason = notice();
  const liveNotice = notice();
  const liveToggle = toggle("See the room", {
    description: "Reachy Mini keeps looking around with its own processor. Off, the camera is used only for a photo a personality asks for.",
    onChange: setLive,
    disabled: true,
  });
  const liveSection = section(
    "Live vision",
    {
      id: "vision-live",
      description:
        "Reachy Mini looks around with its own processor: people and things, by direction. No picture leaves the robot.",
    },
    liveToggle,
    liveReason,
    h(
      "p",
      { class: "vision__note" },
      "In a conversation it looks for faces once a second and for objects every 5 seconds, every third time in more detail; when idle, less often. It uses about a quarter of one of the robot's four cores."
    ),
    liveNotice
  );

  /* Who can see */
  const whoNotice = notice();
  const whoBody = h("div", { class: "vision__who" }, skeleton(4));
  const whoSection = section(
    "Who can see",
    {
      id: "vision-who",
      flush: true,
      description: "Live vision tells a personality what is around only when it may see. Changing the personality talking now restarts its conversation.",
    },
    h("div", { class: "vision__pad" }, whoNotice),
    whoBody
  );

  /* What it sees: the field */
  const stateChip = h("span", { class: "vision__chip" });
  const fieldNotice = notice();
  const field = buildField();
  const stateTitle = h("p", { class: "vision__state-title" });
  const stateText = h("p", { class: "vision__state-text" });
  const legend = h(
    "ul",
    { class: "vision__legend", role: "list" },
    h("li", {}, h("span", { class: "vision__glyph vision__glyph--person", "aria-hidden": "true" }), "Person"),
    h("li", {}, h("span", { class: "vision__glyph vision__glyph--thing", "aria-hidden": "true" }), "Thing"),
    h("li", {}, h("span", { class: "vision__glyph vision__glyph--person is-out", "aria-hidden": "true" }), "Out of view"),
    h("li", {}, h("span", { class: "vision__glyph vision__glyph--gaze", "aria-hidden": "true" }), "Where it looks"),
    h("li", { class: "vision__legend-note" }, "Inner ring close, outer ring far")
  );
  const seesSection = section(
    "What it sees",
    { id: "vision-sees", actions: stateChip },
    field.el,
    h("div", { class: "vision__state", role: "status", "aria-live": "polite" }, stateTitle, stateText),
    fieldNotice,
    legend
  );

  /* Tracks, for exact reading */
  const tracksBody = h("div", { class: "vision__tracks" }, skeleton(3));
  const tracksSection = section(
    "Tracks",
    {
      id: "vision-tracks",
      flush: true,
      description: "The field in numbers. Direction is from the robot's body: plus is to its left, minus to its right.",
    },
    tracksBody
  );

  /* Glances */
  const glancesToggle = toggle("Glance at people who come in", {
    description: "A short look toward someone who appears, then back; never during a dance, an emotion or head tracking.",
    onChange: setGlances,
    disabled: true,
  });
  const glancesSection = section("Glances", { id: "vision-glances" }, glancesToggle);

  /* Diagnostics */
  const numbers = h("div", { class: "vision__numbers" }, skeleton(2));
  const timings = h("div", { class: "vision__numbers" });
  const logCount = h("p", { class: "vision__note" });
  const downloadButton = button("Download debug log", { icon: "download", size: "sm", onClick: download, disabled: true });
  // The Reachy Mini app's window ignores downloads made in the page; a plain address opens in the browser instead.
  const browserLink = h(
    "a",
    { class: "btn btn--ghost btn--sm", href: LOG_URL, target: "_blank", rel: "noopener" },
    icon("external", { size: 16 }),
    h("span", { class: "btn__label" }, "Open in browser")
  );
  const diagnosticsSection = section(
    "Diagnostics",
    { id: "vision-diagnostics", description: "How hard Live vision works, and its log for tuning the tracker." },
    numbers,
    h("h3", { class: "vision__subhead" }, "Median time per step"),
    timings,
    h("h3", { class: "vision__subhead" }, "Debug log"),
    h(
      "p",
      { class: "vision__note" },
      "What the models found in each frame of the last half hour, as directions and scores: no pictures. It is kept in memory only. If the download does nothing (inside the Reachy Mini app), use Open in browser."
    ),
    logCount,
    actions(downloadButton, browserLink)
  );

  root.append(
    pageHeader("Vision", { lede: "What Reachy Mini can see, who may use it, and what it sees right now." }),
    split({
      className: "vision",
      lead: [seesSection],
      side: [cameraSection, liveSection, whoSection],
      main: [tracksSection, glancesSection, diagnosticsSection],
    })
  );

  render(null);
  void loadCamera();
  void loadWho();
  void poll();

  document.addEventListener("visibilitychange", onVisibility, { signal });
  signal.addEventListener("abort", () => clearTimeout(pollTimer), { once: true });

  /* Polling: live_vision.config every 2 s while the page is open and visible. */

  function schedule() {
    clearTimeout(pollTimer);
    if (signal.aborted || document.visibilityState !== "visible") return;
    const busy = config && ["running", "starting", "no_camera"].includes(config.state);
    pollTimer = setTimeout(poll, busy ? REFRESH_MS : IDLE_REFRESH_MS);
  }

  async function poll() {
    if (polling || signal.aborted) return;
    polling = true;
    try {
      const next = await call("live_vision.config");
      if (signal.aborted) return;
      fieldNotice.clear();
      render(next);
    } catch (error) {
      if (signal.aborted) return;
      fieldNotice.show(`Could not ask what the robot sees: ${describeError(error)}. Trying again.`, "danger");
      if (!config) replace(tracksBody, empty({ icon: "alert", title: "No answer yet", text: "Tracks appear once the robot answers." }));
    } finally {
      polling = false;
      schedule();
    }
  }

  function onVisibility() {
    if (document.visibilityState === "visible") void poll();
    else clearTimeout(pollTimer);
  }

  /* Rendering */

  function render(next) {
    if (next) config = next;
    const state = config?.state || "loading";
    const words = STATES[state] || { chip: [state, "neutral"], title: capitalize(state), text: "" };
    field.el.dataset.state = state;
    if (!config) {
      replace(stateChip, chip("Loading", { tone: "neutral" }));
      stateTitle.textContent = "Asking the robot";
      stateText.textContent = "";
      return;
    }
    replace(stateChip, chip(words.chip[0], { tone: words.chip[1] }));
    const tracks = config.state === "running" || config.state === "camera_off" || config.state === "no_camera" ? config.tracks || [] : [];
    stateTitle.textContent = words.title;
    if (state === "running") {
      stateText.textContent = config.line || "Nothing in view yet. People and things appear on the field as Reachy Mini sees them.";
    } else if (state === "error") {
      stateText.textContent = [config.error, words.text].filter(Boolean).join(" ");
    } else {
      stateText.textContent = words.text;
    }
    field.update(tracks);
    const looking = ["running", "camera_off", "no_camera"].includes(state);
    field.setGaze(looking ? config.view : null);
    if (looking) field.showGlance(config.last_glance);
    legend.hidden = !["running", "camera_off", "no_camera"].includes(state);
    renderTracks(tracks, state);
    renderLiveSwitch();
    glancesToggle.set(config.glances);
    glancesToggle.setDisabled(false);
    renderNumbers();
  }

  function renderLiveSwitch() {
    if (!config) return;
    liveToggle.set(config.enabled);
    const cameraOff = camera && !camera.enabled;
    let reason = "";
    if (!config.installed) reason = "Not installed in this copy of the app: it comes with the robot's private Space.";
    else if (cameraOff && !config.enabled) reason = "Turn the camera on first: Live vision uses it.";
    else if (cameraOff) reason = "Paused while the camera is off.";
    liveToggle.setDisabled(!config.installed || (cameraOff && !config.enabled));
    if (reason) liveReason.show(reason, config.installed ? "warning" : "info");
    else liveReason.clear();
  }

  function renderTracks(tracks, state) {
    if (!tracks.length) {
      const text =
        state === "running"
          ? { title: "Nothing in view", text: "People and things appear here, with their direction, as Reachy Mini sees them." }
          : { title: "No tracks", text: "Tracks appear here while Live vision is running." };
      replace(tracksBody, h("div", { class: "vision__pad vision__pad--empty" }, empty({ icon: "vision", ...text })));
      return;
    }
    const sorted = [...tracks].sort((a, b) => (a.state === "out_of_view") - (b.state === "out_of_view") || a.seen_s_ago - b.seen_s_ago);
    replace(
      tracksBody,
      rows(
        ...sorted.map((track) => {
          const out = track.state === "out_of_view";
          const item = row({
            lead: h("span", { class: ["vision__glyph", isPerson(track) ? "vision__glyph--person" : "vision__glyph--thing", out && "is-out"], "aria-hidden": "true" }),
            title: capitalize(track.label),
            meta: `${track.where}, ${out ? `last seen ${ago(track.seen_s_ago)}` : "in view"}`,
            trailing: [
              out ? chip("Out of view") : null,
              h("span", { class: "vision__deg mono", title: "Direction from the robot's body" }, degrees(track.relative_yaw)),
            ],
          });
          if (out) item.classList.add("is-out");
          return item;
        })
      )
    );
  }

  function renderNumbers() {
    if (!config.frames) {
      replace(numbers, h("p", { class: "vision__note" }, "Numbers appear once Live vision has been running."));
      replace(timings, h("p", { class: "vision__note" }, "No timings yet."));
    } else {
      const minutes = Math.round(config.running_s / 60);
      replace(
        numbers,
        facts([
          ["Running for", h("span", { class: "mono" }, minutes ? `${minutes} min` : `${config.running_s} s`)],
          ["Processor", config.cpu_percent == null ? "Measuring" : h("span", {}, h("span", { class: "mono" }, `${config.cpu_percent}%`), " of one core")],
          ["Object frames", h("span", { class: "mono" }, config.yolo_frames.toLocaleString())],
          ["Face frames", h("span", { class: "mono" }, config.face_frames.toLocaleString())],
          ["Missed frames", h("span", { class: "mono" }, (config.missed_frames || 0).toLocaleString())],
        ])
      );
      const median = config.median_ms || {};
      const pairs = TIMINGS.filter(([key]) => median[key] != null).map(([key, label]) => [label, h("span", { class: "mono" }, `${Math.round(median[key])} ms`)]);
      replace(timings, pairs.length ? facts(pairs) : h("p", { class: "vision__note" }, "No timings yet."));
    }
    downloadButton.disabled = !config.log_frames;
    browserLink.hidden = !config.log_frames;
    logCount.textContent = config.log_frames ? `${plural(config.log_frames, "frame")} in the log.` : "The log is empty until Live vision has run.";
  }

  /* Camera */

  async function loadCamera() {
    try {
      camera = await call("vision.get");
      cameraNotice.clear();
    } catch (error) {
      cameraNotice.show(`Could not read the camera switch: ${describeError(error)}`, "danger");
      return;
    }
    renderCamera();
  }

  function renderCamera() {
    cameraToggle.set(camera.enabled);
    cameraToggle.setDisabled(camera.forced_off && !camera.enabled);
    if (camera.forced_off) cameraNotice.show(REASONS.camera_forced_off, "info");
    renderLiveSwitch();
  }

  async function setCamera(enabled) {
    try {
      camera = await call("vision.set", { enabled });
      renderCamera();
      toast(enabled ? "Camera on." : "Camera off. Reachy Mini cannot look until you turn it on.", { tone: "success" });
      void poll();
    } catch (error) {
      toast(`Could not switch the camera: ${explain(error)}`, { tone: "danger" });
      throw error;
    }
  }

  /* Live vision and glances */

  async function setLive(enabled) {
    liveNotice.show(enabled ? "Starting Live vision" : "Stopping Live vision", "busy");
    try {
      const next = await call("live_vision.set_config", { enabled }, { timeoutMs: SWITCH_TIMEOUT_MS });
      liveNotice.clear();
      render(next);
      toast(enabled ? "Live vision on." : "Live vision off.", { tone: "success" });
    } catch (error) {
      liveNotice.show(`Could not switch Live vision: ${describeError(error)}`, "danger");
      throw error;
    }
  }

  async function setGlances(glances) {
    try {
      render(await call("live_vision.set_config", { glances }));
      toast(glances ? "Glances on." : "Glances off.", { tone: "success" });
    } catch (error) {
      toast(`Could not switch glances: ${describeError(error)}`, { tone: "danger" });
      throw error;
    }
  }

  /* Who can see */

  async function loadWho() {
    let list;
    try {
      list = await call("personalities.list");
    } catch (error) {
      whoNotice.show(`Could not load the personalities: ${describeError(error)}`, "danger");
      replace(whoBody);
      return;
    }
    const names = list.choices || [];
    const answers = await Promise.allSettled(names.map((profile) => call("profile_tools.get", { profile })));
    if (signal.aborted) return;
    const entries = names.map((name, index) => ({
      name,
      active: name === list.current,
      tools: answers[index].status === "fulfilled" ? answers[index].value : null,
    }));
    const sample = entries.find((entry) => entry.tools)?.tools;
    if (!sample) {
      whoNotice.show("Could not read the personalities' tools. Reload the page to try again.", "danger");
      replace(whoBody);
      return;
    }
    const available = (sample.available_tools || []).some((tool) => tool.id === TOOL);
    const locked = sample.editable === false;
    if (!available) whoNotice.show("Live vision is not offered as a tool in this copy of the app.", "info");
    else if (locked) whoNotice.show(REASONS.profile_locked, "info");
    else if (entries.some((entry) => !entry.tools)) whoNotice.show("Some personalities could not be read; their switches are off.", "warning");

    // The personality talking now first, then the ones that can see, then the rest.
    const can = (entry) => Boolean(entry.tools?.enabled_tools?.includes(TOOL));
    entries.sort((a, b) => Number(b.active) - Number(a.active) || Number(can(b)) - Number(can(a)));
    const items = entries.map((entry) => whoRow(entry, can(entry), !available || locked || !entry.tools));
    const shortList = entries.filter((entry) => entry.active || can(entry)).length;
    const extra = items.slice(Math.max(shortList, 3));
    const list_ = h("ul", { class: "vision__who-list", role: "list" }, items);
    const more = extra.length
      ? button(`Show all ${plural(entries.length, "personality", "personalities")}`, {
          variant: "ghost",
          size: "sm",
          onClick: () => {
            const open = more.getAttribute("aria-expanded") === "true";
            for (const item of extra) item.hidden = open;
            more.setAttribute("aria-expanded", String(!open));
            more.setLabel(open ? `Show all ${plural(entries.length, "personality", "personalities")}` : "Show fewer");
          },
        })
      : null;
    for (const item of extra) item.hidden = true;
    more?.setAttribute("aria-expanded", "false");
    replace(whoBody, list_, more ? h("div", { class: "vision__pad vision__more" }, more) : null);
  }

  function whoRow(entry, checked, disabled) {
    const name = personalityName(entry.name);
    const item = toggle(name, {
      description: entry.active ? "Talking now" : null,
      checked,
      disabled,
      onChange: (next) => setSeeing(entry, next),
    });
    item.prepend(avatar(avatarFor(entry.name), { size: 36 }));
    item.classList.add("vision__who-row");
    if (entry.active) item.classList.add("is-active");
    return h("li", {}, item);
  }

  async function setSeeing(entry, next) {
    const name = personalityName(entry.name);
    try {
      // Read the tools afresh so another page's change to this personality is kept.
      const current = await call("profile_tools.get", { profile: entry.name });
      const tools = new Set(current.enabled_tools || []);
      if (next) tools.add(TOOL);
      else tools.delete(TOOL);
      entry.tools = await call("profile_tools.save", { profile: entry.name, enabled_tools: [...tools] });
      const restart = entry.active ? " Its conversation restarts." : "";
      toast(next ? `${name} can see the room.${restart}` : `${name} no longer sees the room.${restart}`, { tone: "success" });
    } catch (error) {
      toast(`Could not change ${name}'s tools: ${explain(error)}`, { tone: "danger" });
      throw error;
    }
  }

  /* Debug log */

  async function download() {
    downloadButton.setBusy(true, "Preparing");
    try {
      const { jsonl } = await call("live_vision.log", {}, { timeoutMs: SWITCH_TIMEOUT_MS });
      const link = h("a", {
        href: URL.createObjectURL(new Blob([jsonl], { type: "application/x-ndjson" })),
        download: `live-vision-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-")}.jsonl`,
      });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    } catch (error) {
      toast(`Could not download the log: ${describeError(error)}`, { tone: "danger" });
    } finally {
      downloadButton.setBusy(false);
    }
  }
}

/**
 * The field: the robot at the centre facing up, rings for distance, the camera's view as a wedge ahead, and each
 * track at its direction from the body. Track nodes are kept by id and moved with CSS transitions, never redrawn.
 */
function buildField() {
  const gradientId = uid("field-view");
  const rad = (deg) => (deg * Math.PI) / 180;
  const edge = (deg, r) => [-Math.sin(rad(deg)) * r, -Math.cos(rad(deg)) * r].map((v) => v.toFixed(2));
  const wedge = (half) => {
    const [lx, ly] = edge(half, OUTER);
    const [rx, ry] = edge(-half, OUTER);
    return [`M0 0L${lx} ${ly}A${OUTER} ${OUTER} 0 0 1 ${rx} ${ry}Z`, `M${lx} ${ly}L0 0L${rx} ${ry}`];
  };
  const [viewPath, edgePath] = wedge(HALF_VIEW);
  const view = s("path", { d: viewPath, class: "radar__view", fill: "" });
  const viewEdge = s("path", { d: edgePath, class: "radar__view-edge" });

  const ticks = [];
  for (let deg = 0; deg < 360; deg += 30) {
    const [x1, y1] = edge(deg, OUTER);
    const [x2, y2] = edge(deg, OUTER + (deg % 90 ? 3 : 5));
    ticks.push(s("line", { x1, y1, x2, y2, class: "radar__tick" }));
  }
  const tracksLayer = s("g", { class: "radar__tracks" });
  // Where the head looks: the camera's wedge, a beam, and the robot's face turn together (radar__gaze).
  const beam = s("line", { x1: 0, y1: -15, x2: 0, y2: -OUTER, class: "radar__beam" });
  const robot = s(
    "g",
    { class: "radar__robot" },
    s("circle", { r: 12, class: "radar__robot-body" }),
    s("ellipse", { cx: -4.4, cy: -3.2, rx: 2.6, ry: 2.6, class: "radar__robot-eye" }),
    s("ellipse", { cx: 4.4, cy: -3.2, rx: 2.6, ry: 2.6, class: "radar__robot-eye" })
  );
  const gaze = s("g", { class: "radar__gaze" }, view, viewEdge, beam, robot);
  // A glance toward someone who just appeared: a line that shows for a moment.
  const glance = s("g", { class: "radar__glance" }, s("line", { x1: 0, y1: -15, x2: 0, y2: -(OUTER - 4) }), s("circle", { cy: -(OUTER - 4), r: 2.4 }));
  const svg = s(
    "svg",
    { class: "radar__svg", viewBox: "-128 -128 256 256", role: "img", "aria-label": "Top-down view around Reachy Mini" },
    s(
      "defs",
      {},
      s(
        "radialGradient",
        { id: gradientId, cx: "0", cy: "0", r: String(OUTER), gradientUnits: "userSpaceOnUse" },
        s("stop", { offset: "0", class: "radar__stop radar__stop--near" }),
        s("stop", { offset: "1", class: "radar__stop radar__stop--far" })
      )
    ),
    s("circle", { r: OUTER, class: "radar__disc" }),
    s("circle", { r: RINGS.close, class: "radar__ring" }),
    s("circle", { r: RINGS.mid, class: "radar__ring" }),
    s("circle", { r: OUTER, class: "radar__ring radar__ring--outer" }),
    s("line", { x1: 0, y1: -OUTER, x2: 0, y2: OUTER, class: "radar__axis" }),
    s("line", { x1: -OUTER, y1: 0, x2: OUTER, y2: 0, class: "radar__axis" }),
    ticks,
    s("text", { x: 0, y: -OUTER - 11, class: "radar__compass" }, "Ahead"),
    s("text", { x: 0, y: OUTER + 18, class: "radar__compass" }, "Behind"),
    s("text", { x: -OUTER - 15, y: 3, class: "radar__compass radar__compass--side" }, "Left"),
    s("text", { x: OUTER + 16, y: 3, class: "radar__compass radar__compass--side" }, "Right"),
    glance,
    tracksLayer,
    gaze
  );
  view.setAttribute("fill", `url(#${gradientId})`);
  const el = h("div", { class: "radar", dataset: { state: "loading" } }, svg);

  /* The gaze: an unwrapped angle, so a turn across behind goes the short way, like the tracks. */
  let gazeAngle = 0;
  let gazeHalf = HALF_VIEW;
  function setGaze(direction) {
    const yaw = Number(direction?.yaw) || 0;
    gazeAngle += wrap(yaw - gazeAngle);
    gaze.style.transform = `rotate(${(-gazeAngle).toFixed(2)}deg)`;
    const half = Math.round(Math.min(70, Math.max(25, (Number(direction?.width) || HALF_VIEW * 2) / 2)));
    if (half !== gazeHalf) {
      gazeHalf = half;
      const [d, e] = wedge(half);
      view.setAttribute("d", d);
      viewEdge.setAttribute("d", e);
    }
    svg.setAttribute("aria-label", direction ? `Top-down view around Reachy Mini, looking ${sideOf(yaw)}` : "Top-down view around Reachy Mini");
  }

  let glanceShown = 0;
  let glanceTimer = 0;
  function showGlance(last) {
    if (!last || last.number === glanceShown || Number(last.seconds_ago) > 6) return;
    glanceShown = last.number;
    glance.style.transform = `rotate(${(-(Number(last.yaw) || 0)).toFixed(2)}deg)`;
    glance.classList.add("is-showing");
    clearTimeout(glanceTimer);
    glanceTimer = setTimeout(() => glance.classList.remove("is-showing"), GLANCE_SHOW_MS);
  }

  /** id -> {node, angle (unwrapped, so a move across behind turns the short way), leaving timer} */
  const nodes = new Map();

  function baseRadius(track) {
    const where = track.where || "";
    if (/\bclose\b/.test(where)) return RINGS.close;
    if (/\bfar\b/.test(where)) return RINGS.far - 8;
    return RINGS.mid;
  }

  function update(tracks) {
    const placed = [];
    const seen = new Set();
    const ordered = [...tracks].sort((a, b) => String(a.id).localeCompare(String(b.id), undefined, { numeric: true }));
    for (const track of ordered) {
      const yaw = Number(track.relative_yaw) || 0;
      // Tracks close together on the same ring step outward so their labels stay readable.
      const base = baseRadius(track);
      const crowd = placed.filter((p) => p.base === base && Math.abs(wrap(p.yaw - yaw)) < 12).length;
      const radius = Math.min(base + crowd * 13, OUTER + 10);
      placed.push({ base, yaw });
      const key = String(track.id);
      seen.add(key);
      let entry = nodes.get(key);
      if (!entry) {
        entry = { node: trackNode(), angle: yaw };
        nodes.set(key, entry);
        position(entry, yaw, radius, track);
        entry.node.classList.add("is-entering");
        tracksLayer.append(entry.node);
        requestAnimationFrame(() => requestAnimationFrame(() => entry.node.classList.remove("is-entering")));
      } else {
        if (entry.leaving) {
          clearTimeout(entry.leaving);
          entry.leaving = 0;
          entry.node.classList.remove("is-leaving");
        }
        position(entry, entry.angle + wrap(yaw - entry.angle), radius, track);
      }
    }
    for (const [key, entry] of nodes) {
      if (seen.has(key) || entry.leaving) continue;
      entry.node.classList.add("is-leaving");
      entry.leaving = setTimeout(() => {
        entry.node.remove();
        nodes.delete(key);
      }, 450);
    }
  }

  function trackNode() {
    const label = s("text", { y: 16, class: "radar__label" });
    const node = s(
      "g",
      { class: "radar__track" },
      s("g", { class: "radar__pos" }, s("g", { class: "radar__upright" }, s("circle", { r: 8, class: "radar__halo" }), s("circle", { r: 4.2, class: "radar__mark" }), label))
    );
    node.label = label;
    return node;
  }

  /** Rotate the track to its direction (positive yaw is left: counter-clockwise), out to its ring, label upright. */
  function position(entry, angle, radius, track) {
    entry.angle = angle;
    const { node } = entry;
    node.dataset.kind = isPerson(track) ? "person" : "thing";
    node.classList.toggle("is-out", track.state === "out_of_view");
    node.style.transform = `rotate(${(-angle).toFixed(2)}deg)`;
    node.firstChild.style.transform = `translate(0px, ${(-radius).toFixed(2)}px)`;
    node.firstChild.firstChild.style.transform = `rotate(${angle.toFixed(2)}deg)`;
    if (node.label.textContent !== track.label) node.label.textContent = track.label;
  }

  return { el, update, setGaze, showGlance };
}

/** "straight ahead", "20° left", "35° right". */
function sideOf(yaw) {
  const deg = Math.round(Math.abs(yaw));
  if (deg < 5) return "straight ahead";
  return `${deg}° ${yaw > 0 ? "left" : "right"}`;
}
