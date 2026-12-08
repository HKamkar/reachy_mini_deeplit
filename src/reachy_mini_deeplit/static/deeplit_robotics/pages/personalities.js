/**
 * Personalities: every personality as a card. Use one (personalities.apply), choose the one that starts with the robot
 * (personalities.set_default), and make, edit or delete your own in a sheet: name, instructions, greeting, voice
 * (voices.list) and tools (profile_tools.*). The Vision page owns the seeing tools; the editor keeps them as they are.
 */

import { h, useStyle } from "../core/dom.js";
import { call, describeError } from "../core/rpc.js";
import { personality, refreshPersonality } from "../core/robot.js";
import { avatarFor, personalityName } from "../core/format.js";
import { button, field, iconButton, input, select, textarea } from "../ui/controls.js";
import { actions, avatar, chip, empty, notice, pageHeader, skeleton } from "../ui/layout.js";
import { confirm, openSheet, spinner, toast } from "../ui/overlay.js";
import { toolPicker } from "./tools.js";

const NAME_PATTERN = /^[a-zA-Z0-9_-]+$/;
const USER_PREFIX = "user_personalities/";
// Applying restarts the conversation backend; give it longer than an ordinary call.
const APPLY_TIMEOUT_MS = 30000;

/** The first sentence of a personality's instructions, without Markdown headings or marks. */
function summaryLine(text = "") {
  const flat = text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith("#"))
    .map((line) => line.replace(/^[-*>\d.)\s]+/, "").replace(/[*_`]/g, ""))
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
  const sentence = flat.match(/^.{24,}?[.!?](?=\s|$)/);
  return sentence ? sentence[0] : flat;
}

const shortName = (name) => name.replace(USER_PREFIX, "");
const isOwn = (name) => name.startsWith(USER_PREFIX);

export async function mount({ root, signal, navigate }) {
  await Promise.all([
    useStyle("/static/deeplit_robotics/styles/pages/personalities.css"),
    useStyle("/static/deeplit_robotics/styles/pages/tools.css"),
  ]);

  const state = { items: null, current: null, startup: null, locked: false, lockedTo: null, applying: null };

  const createButton = button("New personality", { variant: "secondary", icon: "plus", onClick: () => openEditor() });
  createButton.disabled = true;
  const lockNotice = notice();
  const applied = h("div", { class: "applied", role: "status", "aria-live": "polite", hidden: true });
  const grid = h(
    "div",
    { class: "pgrid", role: "list", "aria-label": "Personalities" },
    Array.from({ length: 6 }, () =>
      h("div", { class: "pcard pcard--loading", "aria-hidden": "true" }, h("span", { class: "pcard__ghost" }), skeleton(3))
    )
  );

  root.append(
    pageHeader("Personalities", {
      lede: "How Reachy Mini thinks, talks and sounds. Choose one to talk with, or make your own.",
      actions: createButton,
    }),
    lockNotice,
    applied,
    grid
  );

  personality.watch((value) => {
    if (!value) return;
    state.current = value.current;
    state.startup = value.startup;
    if (!state.items) return;
    // A personality made elsewhere (an accessory, another browser) is not in the list yet.
    if (!state.items.some((item) => item.name === value.current)) void load();
    else render();
  }, signal);

  void load();

  async function load() {
    let data;
    try {
      data = await call("personalities.all", {}, { timeoutMs: 20000 });
      state.items = (data.personalities || []).map((p) => ({ name: p.name, line: summaryLine(p.instructions) }));
    } catch {
      // One unreadable profile fails the whole list with details; the names alone still work.
      try {
        data = await call("personalities.list");
        state.items = (data.choices || []).map((name) => ({ name, line: "" }));
      } catch (error) {
        if (signal.aborted) return;
        showError(error);
        return;
      }
    }
    if (signal.aborted) return;
    state.current = data.current;
    state.startup = data.startup || "default";
    state.locked = Boolean(data.locked);
    state.lockedTo = data.locked_to || null;
    createButton.disabled = state.locked;
    if (state.locked) {
      lockNotice.show(
        `Personalities are locked to ${personalityName(state.lockedTo)} on this robot. Switching, editing and new personalities are off.`,
        "warning"
      );
    }
    render();
  }

  function showError(error) {
    grid.replaceChildren(
      h(
        "div",
        { class: "pgrid__message" },
        notice(`Could not load the personalities: ${describeError(error)}`, "danger"),
        actions(button("Try again", { variant: "secondary", size: "sm", icon: "refresh", onClick: () => void load() }))
      )
    );
  }

  function render() {
    const focused = document.activeElement?.closest?.(".pcard")?.dataset.name;
    if (!state.items.length) {
      grid.replaceChildren(
        h(
          "div",
          { class: "pgrid__message" },
          empty({
            icon: "personalities",
            title: "No personalities yet",
            text: "Make one: give it a name and write how it should talk.",
            action: state.locked ? null : button("New personality", { variant: "secondary", icon: "plus", onClick: () => openEditor() }),
          })
        )
      );
      return;
    }
    grid.replaceChildren(...state.items.map(card));
    if (focused) grid.querySelector(`.pcard[data-name="${CSS.escape(focused)}"] .pcard__main`)?.focus({ preventScroll: true });
  }

  function card(item) {
    const label = personalityName(item.name);
    const isCurrent = item.name === state.current;
    const isStartup = item.name === state.startup;
    const own = isOwn(item.name);
    const editable = own && !state.locked;
    const blocked = state.locked && item.name !== state.lockedTo;

    const main = isCurrent
      ? button("Go to Talk", { variant: "secondary", size: "sm", icon: "talk", onClick: () => navigate("#/") })
      : button("Use", { variant: "secondary", size: "sm", icon: "play", disabled: blocked || state.locked || Boolean(state.applying), onClick: () => use(item) });
    main.classList.add("pcard__main");
    if (!isCurrent) main.setAttribute("aria-label", `Use ${label}`);
    if (state.applying === item.name) main.setBusy(true, "Switching");

    const tools = [];
    if (!isStartup && !state.locked) {
      const startup = iconButton("power", `Start ${label} with the robot`, { variant: "ghost", size: 18 });
      startup.addEventListener("click", () => makeStartup(item, startup));
      tools.push(startup);
    }
    tools.push(
      iconButton("tools", `Tools for ${label}`, {
        variant: "ghost",
        size: 18,
        onClick: () => navigate(`#/tools?profile=${encodeURIComponent(item.name)}&from=personalities`),
      })
    );
    if (editable) tools.push(iconButton("edit", `Edit ${label}`, { variant: "ghost", size: 18, onClick: () => openEditor(item) }));
    if (editable && !isCurrent && !isStartup) {
      const remove = iconButton("trash", `Delete ${label}`, { variant: "ghost", size: 18 });
      remove.classList.add("pcard__delete");
      remove.addEventListener("click", () => onDelete(item, remove));
      tools.push(remove);
    }

    return h(
      "article",
      { class: ["pcard", isCurrent && "is-current", blocked && "is-blocked"], role: "listitem", dataset: { name: item.name }, "aria-label": label },
      h(
        "div",
        { class: "pcard__top" },
        avatar(avatarFor(item.name), { size: 56 }),
        h(
          "div",
          { class: "pcard__id" },
          h("h2", { class: "pcard__name" }, label),
          h(
            "div",
            { class: "pcard__chips" },
            isCurrent ? chip("Talking now", { tone: "accent" }) : null,
            isStartup ? chip("Starts with the robot", { icon: "power" }) : null,
            own ? chip("Yours", { tone: "purple" }) : null
          )
        )
      ),
      item.line ? h("p", { class: "pcard__line" }, item.line) : h("p", { class: "pcard__line pcard__line--none" }, "No description."),
      h("div", { class: "pcard__foot" }, main, h("div", { class: "pcard__tools" }, tools))
    );
  }

  /* Actions */
  async function use(item) {
    state.applying = item.name;
    render();
    applied.hidden = true;
    try {
      await call("personalities.apply", { name: item.name, persist: false, force: false }, { timeoutMs: APPLY_TIMEOUT_MS });
      if (signal.aborted) return;
      state.applying = null;
      state.current = item.name;
      await refreshPersonality();
      if (signal.aborted) return;
      render();
      showApplied(item.name, "is talking now.");
    } catch (error) {
      if (signal.aborted) return;
      state.applying = null;
      render();
      toast(`Could not switch to ${personalityName(item.name)}: ${describeError(error)}`, { tone: "danger" });
    }
  }

  function showApplied(name, words) {
    const go = button("Go to Talk", { variant: "primary", size: "sm", icon: "talk", onClick: () => navigate("#/") });
    applied.replaceChildren(
      avatar(avatarFor(name), { size: 36 }),
      h("p", { class: "applied__text" }, h("strong", {}, personalityName(name)), ` ${words}`),
      go,
      iconButton("x", "Dismiss", { variant: "ghost", size: 18, onClick: () => (applied.hidden = true) })
    );
    applied.hidden = false;
    go.focus({ preventScroll: true });
    applied.scrollIntoView({ block: "nearest", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  }

  async function makeStartup(item, control) {
    control.disabled = true;
    control.replaceChildren(spinner("Saving"));
    try {
      await call("personalities.set_default", { name: item.name });
      if (signal.aborted) return;
      state.startup = item.name;
      await refreshPersonality();
      if (signal.aborted) return;
      render();
      toast(`${personalityName(item.name)} now starts with the robot.`, { tone: "success" });
    } catch (error) {
      if (signal.aborted) return;
      render();
      toast(`Could not save it: ${describeError(error)}`, { tone: "danger" });
    }
  }

  async function onDelete(item, control) {
    const label = personalityName(item.name);
    const ok = await confirm({
      title: `Delete ${label}?`,
      message: "Its instructions, voice and tool choices are removed from the robot. This cannot be undone.",
      confirmLabel: "Delete personality",
      danger: true,
      signal,
    });
    if (!ok) return;
    control.disabled = true;
    control.replaceChildren(spinner("Deleting"));
    try {
      await call("personalities.delete", { name: item.name });
      if (signal.aborted) return;
      state.items = state.items.filter((entry) => entry.name !== item.name);
      render();
      toast(`${label} deleted.`, { tone: "success" });
    } catch (error) {
      if (signal.aborted) return;
      render();
      toast(`Could not delete ${label}: ${describeError(error)}`, { tone: "danger" });
    }
  }

  /* The editor: a new personality (no item) or one of your own. */
  function openEditor(item) {
    const isEdit = Boolean(item);
    const label = isEdit ? personalityName(item.name) : "";

    const nameInput = input({ value: isEdit ? shortName(item.name) : "", placeholder: "zen_master", name: "name" });
    nameInput.spellcheck = false;
    nameInput.setAttribute("autocapitalize", "none");
    if (isEdit) nameInput.readOnly = true;
    const nameField = field("Name", nameInput, {
      hint: isEdit ? "The name cannot change. Make a new personality for another name." : "Letters, numbers, dashes and underscores.",
    });
    const nameHint = nameField.querySelector(".field__hint");
    nameInput.addEventListener("input", () => {
      nameField.setError("");
      const value = nameInput.value.trim();
      nameHint.textContent = value ? `Shown as ${personalityName(value)}. Letters, numbers, dashes and underscores.` : "Letters, numbers, dashes and underscores.";
    });

    const instructions = textarea({
      rows: 9,
      placeholder: "You are a calm, slow-speaking zen guide. Pause between sentences and invite the user to breathe.",
      name: "instructions",
    });
    const instructionsField = field("Instructions", instructions, { hint: "Who it is and how it talks. Write it as you would brief an actor." });
    instructions.addEventListener("input", () => instructionsField.setError(""));
    const greeting = textarea({ rows: 3, placeholder: "Start the conversation with a short greeting in character.", name: "greeting" });
    const greetingField = field("Greeting", greeting, { hint: "How it opens a conversation. Leave it empty for no greeting." });
    const voiceHome = h("div", { class: "editor__voice" }, skeleton(1));

    const picker = toolPicker();
    const toolsHome = h("div", {}, skeleton(5));
    const restore = button("Restore defaults", { variant: "ghost", size: "sm", icon: "refresh", onClick: onRestore });
    restore.hidden = true;
    const formNotice = notice();

    const form = h(
      "form",
      { class: "editor", novalidate: true, onSubmit: (event) => (event.preventDefault(), save()) },
      h("div", { class: "editor__fields" }, nameField, instructionsField, greetingField, voiceHome),
      h(
        "section",
        { class: "editor__tools", "aria-labelledby": "editor-tools-title" },
        h(
          "header",
          { class: "editor__tools-head" },
          h(
            "div",
            {},
            h("h3", { id: "editor-tools-title" }, "Tools"),
            h("p", { class: "field__hint" }, isEdit ? "What it can do. Changes apply when you save." : "What it can do. It starts with the default personality's tools.")
          ),
          restore
        ),
        toolsHome
      ),
      formNotice,
      h("button", { type: "submit", hidden: true, tabindex: "-1" })
    );

    const cancel = button("Cancel", { variant: "ghost", onClick: () => sheet.close() });
    const saveButton = button(isEdit ? "Save changes" : "Create and use", { variant: "primary", icon: "check", onClick: () => save() });
    saveButton.disabled = true;
    const sheet = openSheet({
      title: isEdit ? `Edit ${label}` : "New personality",
      description: isEdit ? "Change how it thinks, talks and sounds." : "Give Reachy Mini a new character.",
      content: form,
      footer: [cancel, saveButton],
      size: "lg",
      signal,
    });
    queueMicrotask(() => (isEdit ? instructions : nameInput).focus());

    let voiceSelect = null;
    let toolsPayload = null;
    const profileId = isEdit ? item.name : "default";

    Promise.all([
      isEdit ? call("personalities.load", { name: item.name }) : Promise.resolve(null),
      call("voices.list").catch(() => []),
      call("profile_tools.get", { profile: profileId }).catch((error) => ({ error })),
    ]).then(
      ([data, voices, tools]) => {
        if (signal.aborted) return;
        if (data) {
          instructions.value = data.instructions || "";
          greeting.value = data.greeting || "";
        }
        // No voices (the backend did not answer) leaves the voice as it is.
        if (Array.isArray(voices) && voices.length) {
          const chosen = data && data.uses_default_voice === false ? data.voice || "" : "";
          const options = [{ value: "", label: "Default voice" }, ...voices.map((v) => ({ value: v, label: personalityName(v) }))];
          if (chosen && !voices.includes(chosen)) options.push({ value: chosen, label: personalityName(chosen) });
          voiceSelect = select(options, { value: chosen, name: "voice" });
          voiceHome.replaceChildren(field("Voice", voiceSelect, { hint: "Reachy Mini speaks with this voice whenever this personality is on." }));
        } else {
          voiceHome.replaceChildren();
        }
        if (tools?.error) {
          toolsHome.replaceChildren(notice(`Could not load the tools: ${describeError(tools.error)}`, "danger"));
        } else {
          toolsPayload = tools;
          picker.load(tools);
          restore.hidden = !isEdit || !tools.overridden || tools.editable === false;
          toolsHome.replaceChildren(picker);
        }
        saveButton.disabled = false;
      },
      (error) => {
        if (signal.aborted) return;
        form.replaceChildren(notice(`Could not open ${label}: ${describeError(error)}`, "danger"));
      }
    );

    async function onRestore() {
      const ok = await confirm({
        title: "Restore the default tools?",
        message: `${label} goes back to the tools it was made with.`,
        confirmLabel: "Restore defaults",
        signal,
      });
      if (!ok) return;
      restore.setBusy(true, "Restoring");
      try {
        toolsPayload = await call("profile_tools.reset", { profile: item.name });
        picker.load(toolsPayload);
        restore.hidden = true;
        toast("Default tools restored.", { tone: "success" });
      } catch (error) {
        formNotice.show(`Could not restore the tools: ${describeError(error)}`, "danger");
      } finally {
        restore.setBusy(false);
      }
    }

    async function save() {
      if (saveButton.disabled) return;
      const name = nameInput.value.trim();
      const text = instructions.value.trim();
      let invalid = null;
      if (!isEdit && !name) invalid = [nameField, "Give it a name.", nameInput];
      else if (!isEdit && !NAME_PATTERN.test(name)) invalid = [nameField, "Use only letters, numbers, dashes and underscores.", nameInput];
      else if (!text) invalid = [instructionsField, "Write how it should think and talk.", instructions];
      if (invalid) {
        invalid[0].setError(invalid[1]);
        invalid[2].focus();
        return;
      }
      const payload = { name: isEdit ? shortName(item.name) : name, instructions: text, greeting: greeting.value.trim() };
      if (voiceSelect) payload.voice = voiceSelect.control.value;
      if (isEdit) payload.overwrite = true;
      else {
        payload.overwrite = false;
        if (toolsPayload) payload.tools_text = picker.selection().map((id) => `${id}\n`).join("");
      }

      saveButton.setBusy(true, isEdit ? "Saving" : "Creating");
      cancel.disabled = true;
      formNotice.clear();
      let saved;
      try {
        const result = await call("personalities.save", payload);
        saved = result?.value || (isEdit ? item.name : `${USER_PREFIX}${name}`);
        if (isEdit && toolsPayload && picker.changes()) {
          formNotice.show("Saving its tools.", "busy");
          await call("profile_tools.save", { profile: item.name, enabled_tools: picker.selection() });
        }
      } catch (error) {
        if (signal.aborted) return;
        saveButton.setBusy(false);
        cancel.disabled = false;
        formNotice.clear();
        if (error?.reason === "profile_exists" || error?.reason === "invalid_name") {
          nameField.setError(describeError(error));
          nameInput.focus();
        } else {
          formNotice.show(`Could not save it: ${describeError(error)}`, "danger");
        }
        return;
      }
      // A new personality starts at once; an edit of the one talking now restarts it with the changes.
      let restart = !isEdit || saved === state.current;
      if (restart) {
        formNotice.show(isEdit ? "Restarting the conversation with your changes." : "Starting it.", "busy");
        try {
          await call("personalities.apply", { name: saved, persist: false, force: isEdit }, { timeoutMs: APPLY_TIMEOUT_MS });
        } catch (error) {
          restart = false;
          toast(`Saved, but could not start it: ${describeError(error)}`, { tone: "danger" });
        }
        await refreshPersonality();
      }
      if (signal.aborted) return;
      sheet.close(true);
      await load();
      if (restart) showApplied(saved, isEdit ? "is talking now, with your changes." : "is ready and talking now.");
      else if (isEdit && saved !== state.current) toast(`${personalityName(saved)} saved. The changes apply the next time it is used.`, { tone: "success" });
    }
  }
}
