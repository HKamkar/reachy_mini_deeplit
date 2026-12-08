/**
 * Tools: what each personality may use (profile_tools.*), and the tool sources installed on the robot: Hugging Face
 * Spaces and custom MCP servers (tool_spaces.*). Seeing (the camera and Live vision) is set on the Vision page, so it
 * shows here as one link, and saving keeps those tools as they are.
 *
 * Also exports toolPicker(), the grouped tool switches the personality editor uses too.
 */

import { h, on, useStyle } from "../core/dom.js";
import { call, describeError } from "../core/rpc.js";
import { avatarFor, personalityName, plural, toolName } from "../core/format.js";
import { button, field, iconButton, input, select, toggle } from "../ui/controls.js";
import { avatar, chip, empty, notice, pageHeader, row, rows, section, skeleton } from "../ui/layout.js";
import { confirm, icon, spinner, toast } from "../ui/overlay.js";

const TOOL_SOURCE_TIMEOUT_MS = 60000;

/** Tools the Vision page owns: never shown as switches, and saved exactly as they were. */
export const VISION_TOOLS = Object.freeze(new Set(["camera", "live_vision"]));

/** The built-in tools carry no description in the catalog; these say what each lets the robot do. */
const BUILT_IN = Object.freeze({
  create_accessory_personality: "Makes a new personality and writes it onto the accessory on its head.",
  dance: "Dances when asked.",
  stop_dance: "Stops a dance.",
  play_emotion: "Shows an emotion with its head and antennas.",
  stop_emotion: "Stops an emotion.",
  remember: "Saves short facts about you for later conversations.",
  forget: "Forgets a saved fact when asked.",
  get_time: "Tells the date and time, anywhere in the world.",
  go_to_sleep: "Goes to sleep when you want to end the conversation.",
  head_tracking: "Follows your face with its head.",
  idle_do_nothing: "Stays still and quiet when nothing is happening.",
  move_head: "Turns its head left, right, up or down.",
  robot_status: "Answers questions about itself: name, software, Wi-Fi, account.",
  sweep_look: "Looks around the room, from left to right.",
  volume_control: "Reads or changes its speaker and microphone volume.",
});

const SOURCE_REASONS = Object.freeze({
  invalid_tool_space_slug: "Enter a Space as owner/name, or the full URL of an MCP server.",
  tool_spaces_unavailable: "Could not read the installed tool sources.",
});

/** A line icon this page needs that the shared set lacks (same 24 grid, stroke 1.6). */
export function localIcon(paths, size = 18) {
  const span = h("span", { class: "icon", style: { "--icon-size": `${size}px` } });
  span.innerHTML =
    `<svg viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.6" ` +
    `stroke-linecap="round" stroke-linejoin="round" focusable="false" aria-hidden="true">${paths}</svg>`;
  return span;
}
const CHEVRON_LEFT = '<path d="m15 18-6-6 6-6"/>';

/** Group label for a catalog entry. */
function groupFor(tool) {
  if (tool.kind === "shared") return { key: "0:built-in", title: "Built in", meta: "Part of Reachy Mini's app." };
  if (tool.kind === "external") return { key: "3:external", title: "Your own tools", meta: "From the tools folder on the robot." };
  if (tool.kind === "unavailable")
    return { key: "4:unavailable", title: "No longer available", meta: "Switched on, but their source is gone. Switch them off to tidy up." };
  const isSpace = tool.source.includes("/");
  return isSpace
    ? { key: `1:${tool.source}`, title: personalityName(tool.source.split("/").at(-1)), meta: `Hugging Face Space · ${tool.source}` }
    : { key: `2:${tool.source}`, title: tool.source, meta: "MCP server" };
}

/**
 * Grouped tool switches for one personality. Switching only changes the selection here; the caller saves it.
 * load(payload) takes a profile_tools payload; selection() is the enabled list to save (the Vision page's tools kept
 * as they were); changes() counts what differs from the loaded state; setDisabled(bool).
 */
export function toolPicker({ onChange } = {}) {
  const el = h("div", { class: "tool-picker" });
  let initial = [];
  let selected = new Set();
  let toggles = [];
  let disabled = false;

  function load(payload) {
    initial = [...(payload.enabled_tools || [])];
    selected = new Set(initial);
    render(payload);
  }

  function render(payload) {
    const groups = new Map();
    const tools = [
      ...(payload.available_tools || []),
      ...(payload.unavailable_enabled_tools || []).map((id) => ({ id, kind: "unavailable", source: "", description: "" })),
    ];
    let seesWith = null;
    for (const tool of tools) {
      if (VISION_TOOLS.has(tool.id)) {
        seesWith = seesWith || selected.has(tool.id);
        continue;
      }
      const group = groupFor(tool);
      if (!groups.has(group.key)) groups.set(group.key, { ...group, tools: [] });
      groups.get(group.key).tools.push(tool);
    }
    toggles = [];
    const blocks = [...groups.values()]
      .sort((a, b) => a.key.localeCompare(b.key))
      .map((group) => {
        const count = h("span", { class: "tool-group__count" });
        const items = group.tools.map((tool) => {
          const t = toggle(toolName(tool.id), {
            description: tool.description || BUILT_IN[tool.id] || (tool.kind === "unavailable" ? tool.id : null),
            checked: selected.has(tool.id),
            disabled,
            onChange: (on) => {
              if (on) selected.add(tool.id);
              else selected.delete(tool.id);
              updateCount();
              onChange?.();
            },
          });
          t.classList.add("tool-toggle");
          toggles.push(t);
          return t;
        });
        const updateCount = () => {
          const onCount = group.tools.filter((tool) => selected.has(tool.id)).length;
          count.textContent = `${onCount} of ${group.tools.length} on`;
        };
        updateCount();
        return h(
          "section",
          { class: ["tool-group", group.key.startsWith("4:") && "tool-group--gone"] },
          h(
            "header",
            { class: "tool-group__head" },
            h("div", { class: "tool-group__titles" }, h("h3", { class: "tool-group__title" }, group.title), h("p", { class: "tool-group__meta" }, group.meta)),
            count
          ),
          h("div", { class: "tool-group__list" }, items)
        );
      });
    const seeing =
      seesWith === null
        ? null
        : rows(
            row({
              lead: "vision",
              title: "Seeing",
              meta: "Camera and live vision are set on the Vision page",
              href: "#/vision",
              trailing: [chip(seesWith ? "On" : "Off", { tone: seesWith ? "accent" : "neutral" }), icon("chevron-right", { size: 18 })],
            })
          );
    if (!blocks.length && !seeing) {
      el.replaceChildren(empty({ icon: "tools", title: "No tools to choose from", text: "Add a tool source below to give Reachy Mini more to do." }));
      return;
    }
    el.replaceChildren(...[seeing && h("div", { class: "tool-picker__seeing" }, seeing), ...blocks].filter(Boolean));
  }

  el.load = load;
  el.selection = () => [...initial.filter((id) => selected.has(id)), ...[...selected].filter((id) => !initial.includes(id))];
  el.changes = () => {
    const before = new Set(initial);
    let n = 0;
    for (const id of selected) if (!before.has(id)) n += 1;
    for (const id of before) if (!selected.has(id)) n += 1;
    return n;
  };
  el.enabledCount = () => [...selected].filter((id) => !VISION_TOOLS.has(id)).length;
  el.setDisabled = (next) => {
    disabled = Boolean(next);
    for (const t of toggles) t.setDisabled(disabled);
  };
  return el;
}

export async function mount({ root, signal, params }) {
  await useStyle("/static/deeplit_robotics/styles/pages/tools.css");

  const fromPersonalities = params.get("from") === "personalities";
  let profile = params.get("profile");
  let payload = null;
  let busy = false;

  /* Tool access */
  const profileSelect = select([], {});
  const profileField = field("Personality", profileSelect, { hint: "Each personality has its own set of tools." });
  profileSelect.control.disabled = true;
  const summary = h("div", { class: "access-summary", hidden: true });
  const accessNotice = notice();
  const picker = toolPicker({ onChange: syncBar });
  const pickerHome = h("div", { class: "access-tools" }, skeleton(6));
  const resetButton = button("Restore defaults", { variant: "ghost", size: "sm", icon: "refresh", onClick: onReset });
  resetButton.hidden = true;

  const barText = h("p", { class: "savebar__text", role: "status", "aria-live": "polite" });
  const discardButton = button("Discard", { variant: "ghost", size: "sm", onClick: () => payload && render(payload) });
  const saveButton = button("Save", { variant: "primary", size: "sm", icon: "check", onClick: onSave });
  const saveBar = h("div", { class: "savebar", hidden: true }, barText, h("div", { class: "savebar__actions" }, discardButton, saveButton));

  const access = section(
    "Tool access",
    {
      id: "tool-access",
      description: "Switch on what this personality may use. Changes apply when you save; the conversation restarts if it is talking now.",
      actions: resetButton,
    },
    h("div", { class: "access-head" }, profileField, summary),
    accessNotice,
    pickerHome,
    saveBar
  );

  /* Tool sources */
  const sourceList = h("div", { class: "sources__list" }, skeleton(3));
  const sourceNotice = notice();
  const slugInput = input({ placeholder: "owner/space-name or https://…", name: "slug" });
  slugInput.setAttribute("autocapitalize", "none");
  slugInput.setAttribute("enterkeyhint", "go");
  slugInput.spellcheck = false;
  const slugField = field("Space or MCP server URL", slugInput, {
    hint: "A Hugging Face Space that offers MCP tools (owner/name), or the address of your own MCP server.",
  });
  const aliasInput = input({ placeholder: "From the host name", name: "alias" });
  aliasInput.setAttribute("autocapitalize", "none");
  const tokenInput = input({ type: "password", placeholder: "None", name: "token", autocomplete: "new-password" });
  const insecure = toggle("Allow plain HTTP", {
    description: "Sends the token unencrypted, where anyone on the network can read it. Only for servers on your own network.",
  });
  const serverFields = h(
    "div",
    { class: "sources__server", hidden: true },
    h(
      "div",
      { class: "sources__pair" },
      field("Alias", aliasInput, { hint: "Its tools are named after it." }),
      field("Token", tokenInput, { hint: "Sent as a bearer token; saved on the robot." })
    ),
    insecure,
    h("p", { class: "field__hint" }, "Put a secret in the token field, never in the URL.")
  );
  const addButton = button("Add source", { variant: "secondary", icon: "plus", type: "submit" });
  const form = h(
    "form",
    { class: "sources__form", novalidate: true },
    h("h3", { class: "sources__form-title" }, "Add a source"),
    slugField,
    serverFields,
    h("div", { class: "actions" }, addButton)
  );
  const sources = section(
    "Tool sources",
    {
      id: "tool-sources",
      description: "Hugging Face Spaces and MCP servers that give Reachy Mini more tools. A new source's tools stay off until you switch them on.",
    },
    sourceList,
    sourceNotice,
    form
  );

  const back = fromPersonalities
    ? h("a", { class: "btn btn--ghost btn--sm tools-back", href: "#/personalities" }, localIcon(CHEVRON_LEFT, 16), h("span", { class: "btn__label" }, "Personalities"))
    : null;

  root.append(
    pageHeader("Tools", { lede: "What each personality can do, and where its tools come from.", actions: back }),
    h("div", { class: "tools-layout" }, access, sources)
  );

  /* Wiring */
  on(profileSelect.control, "change", async () => {
    const next = profileSelect.control.value;
    if (!(await confirmDiscard())) {
      profileSelect.control.value = payload?.profile || "";
      return;
    }
    await loadAccess(next);
  }, signal);
  on(window, "beforeunload", (event) => {
    if (picker.changes()) event.preventDefault();
  }, signal);
  on(slugInput, "input", () => {
    serverFields.hidden = !isServerUrl();
    slugField.setError("");
  }, signal);
  on(form, "submit", onAdd, signal);

  void loadAccess(profile);
  void loadSources();

  /* Access */
  async function loadAccess(name) {
    setBusy(true);
    accessNotice.clear();
    try {
      const next = await call("profile_tools.get", name ? { profile: name } : {});
      if (signal.aborted) return;
      render(next);
    } catch (error) {
      if (signal.aborted) return;
      accessNotice.show(`Could not load the tools: ${describeError(error)}`, "danger");
      if (payload) profileSelect.control.value = payload.profile;
      else pickerHome.replaceChildren();
    } finally {
      if (!signal.aborted) setBusy(false);
    }
  }

  function render(next) {
    payload = next;
    profile = next.profile;
    const editable = next.editable !== false;
    profileSelect.control.replaceChildren(
      ...(next.profiles || []).map((p) => h("option", { value: p.id }, `${personalityName(p.id)}${p.active ? " (talking now)" : ""}`))
    );
    profileSelect.control.value = next.profile;
    picker.load(next);
    picker.setDisabled(!editable || busy);
    if (pickerHome.firstChild !== picker) pickerHome.replaceChildren(picker);
    resetButton.hidden = !editable || !next.overridden;
    renderSummary();
    if (!editable) accessNotice.show("Tools are locked on this robot.", "warning");
    syncBar();
    const query = new URLSearchParams({ profile: next.profile });
    if (fromPersonalities) query.set("from", "personalities");
    history.replaceState(null, "", `#/tools?${query}`);
  }

  function renderSummary() {
    if (!payload) return;
    summary.hidden = false;
    summary.replaceChildren(
      avatar(avatarFor(payload.profile), { size: 44 }),
      h(
        "div",
        { class: "access-summary__text" },
        h("p", { class: "access-summary__count" }, `${plural(picker.enabledCount(), "tool")} on`),
        h(
          "div",
          { class: "access-summary__chips" },
          payload.is_active ? chip("Talking now", { tone: "accent" }) : null,
          chip(payload.overridden ? "Customized" : "Default tools"),
          payload.editable === false ? chip("Locked", { tone: "warning" }) : null
        )
      )
    );
  }

  function syncBar() {
    const n = picker.changes();
    saveBar.hidden = n === 0;
    barText.textContent = n ? `${plural(n, "unsaved change")}` : "";
    renderSummary();
  }

  function setBusy(next) {
    busy = next;
    access.toggleAttribute("aria-busy", next);
    profileSelect.control.disabled = next || !payload?.profiles?.length;
    picker.setDisabled(next || payload?.editable === false);
    resetButton.disabled = next;
    discardButton.disabled = next;
  }

  async function confirmDiscard() {
    if (!picker.changes()) return true;
    return confirm({
      title: "Discard your tool changes?",
      message: `The changes for ${personalityName(payload.profile)} are not saved yet.`,
      confirmLabel: "Discard changes",
      danger: true,
      signal,
    });
  }

  async function onSave() {
    if (!payload) return;
    setBusy(true);
    saveButton.setBusy(true, "Saving");
    accessNotice.clear();
    try {
      const next = await call("profile_tools.save", { profile: payload.profile, enabled_tools: picker.selection() });
      if (signal.aborted) return;
      render(next);
      toast(
        next.is_active
          ? "Tools saved. The conversation restarts with them."
          : `Tools saved. They apply the next time ${personalityName(next.profile)} is chosen.`,
        { tone: "success" }
      );
    } catch (error) {
      if (signal.aborted) return;
      accessNotice.show(`Could not save the tools: ${describeError(error)}`, "danger");
    } finally {
      if (!signal.aborted) {
        saveButton.setBusy(false);
        setBusy(false);
      }
    }
  }

  async function onReset() {
    if (!payload) return;
    const ok = await confirm({
      title: "Restore the default tools?",
      message: `${personalityName(payload.profile)} goes back to the tools it came with. Your choice for it is removed.`,
      confirmLabel: "Restore defaults",
      signal,
    });
    if (!ok) return;
    setBusy(true);
    resetButton.setBusy(true, "Restoring");
    try {
      const next = await call("profile_tools.reset", { profile: payload.profile });
      if (signal.aborted) return;
      render(next);
      toast("Default tools restored.", { tone: "success" });
    } catch (error) {
      if (signal.aborted) return;
      accessNotice.show(`Could not restore the defaults: ${describeError(error)}`, "danger");
    } finally {
      if (!signal.aborted) {
        resetButton.setBusy(false);
        setBusy(false);
      }
    }
  }

  /* Sources */
  let sourcesEditable = true;
  async function loadSources() {
    try {
      const result = await call("tool_spaces.list");
      if (!signal.aborted) renderSources(result);
    } catch (error) {
      if (signal.aborted) return;
      sourceList.replaceChildren();
      sourceNotice.show(`Could not load the tool sources: ${SOURCE_REASONS[error?.reason] || describeError(error)}`, "danger");
    }
  }

  function renderSources(result) {
    sourcesEditable = result?.editable !== false;
    const spaces = Array.isArray(result?.spaces) ? result.spaces : [];
    form.hidden = !sourcesEditable;
    if (!sourcesEditable) sourceNotice.show("Tool sources are locked on this robot.", "warning");
    if (!spaces.length) {
      sourceList.replaceChildren(
        empty({ icon: "box", title: "No tool sources yet", text: "Add a Hugging Face Space or your own MCP server below to give Reachy Mini new tools." })
      );
      return;
    }
    sourceList.replaceChildren(
      rows(
        ...spaces.map((space) => {
          const isSpace = space.slug.includes("/");
          const meta = [plural(Number(space.tool_count) || 0, "tool"), isSpace ? "Hugging Face Space" : "MCP server", space.private && "Private"]
            .filter(Boolean)
            .join(" · ");
          const remove = iconButton("trash", `Remove ${space.slug}`, { variant: "ghost", size: 18 });
          remove.disabled = !sourcesEditable;
          remove.classList.add("sources__remove");
          remove.addEventListener("click", () => onRemove(space, remove));
          return row({
            lead: isSpace ? "box" : "globe",
            title: isSpace ? personalityName(space.slug.split("/").at(-1)) : space.slug,
            meta: [h("span", { class: "sources__meta" }, meta), isSpace ? h("span", { class: "sources__slug", title: space.slug }, space.slug) : null],
            trailing: remove,
          });
        })
      )
    );
  }

  function isServerUrl() {
    return /^https?:\/\//i.test(slugInput.value.trim());
  }

  async function onAdd(event) {
    event.preventDefault();
    const slug = slugInput.value.trim();
    if (!slug) {
      slugField.setError("Enter a Space or an MCP server URL.");
      slugInput.focus();
      return;
    }
    if (!(await confirmDiscard())) return;
    slugField.setError("");
    sourceNotice.show(`Checking ${slug}. This can take up to a minute.`, "busy");
    setFormBusy(true);
    try {
      const options = isServerUrl()
        ? { alias: aliasInput.value.trim() || null, token: tokenInput.value || null, allow_insecure_http: insecure.control.getAttribute("aria-checked") === "true" }
        : {};
      const result = await call("tool_spaces.add", { slug, ...options }, { timeoutMs: TOOL_SOURCE_TIMEOUT_MS });
      if (signal.aborted) return;
      slugInput.value = "";
      aliasInput.value = "";
      tokenInput.value = "";
      insecure.set(false);
      serverFields.hidden = true;
      renderSources(result);
      sourceNotice.show("Added. Switch its tools on for the personalities that should use them.", "success");
      await loadAccess(profile);
    } catch (error) {
      if (signal.aborted) return;
      sourceNotice.clear();
      slugField.setError(`Could not add it: ${SOURCE_REASONS[error?.reason] || describeError(error)}`);
    } finally {
      if (!signal.aborted) setFormBusy(false);
    }
  }

  function setFormBusy(next) {
    addButton.setBusy(next, "Checking");
    for (const el of [slugInput, aliasInput, tokenInput]) el.disabled = next;
    insecure.setDisabled(next);
    sourceList.querySelectorAll("button").forEach((b) => (b.disabled = next || !sourcesEditable));
  }

  async function onRemove(space, removeButton) {
    if (!(await confirmDiscard())) return;
    const ok = await confirm({
      title: `Remove ${space.slug}?`,
      message: "Its tools are switched off for every personality. You can add it again later.",
      confirmLabel: "Remove source",
      danger: true,
      signal,
    });
    if (!ok) return;
    removeButton.disabled = true;
    removeButton.replaceChildren(spinner("Removing"));
    sourceNotice.show(`Removing ${space.slug}.`, "busy");
    try {
      const result = await call("tool_spaces.remove", { slug: space.slug }, { timeoutMs: TOOL_SOURCE_TIMEOUT_MS });
      if (signal.aborted) return;
      renderSources(result);
      sourceNotice.show(`Removed ${space.slug}.`, "success");
      await loadAccess(profile);
    } catch (error) {
      if (signal.aborted) return;
      removeButton.disabled = false;
      removeButton.replaceChildren(icon("trash", { size: 18 }));
      sourceNotice.show(`Could not remove it: ${describeError(error)}`, "danger");
    }
  }
}
