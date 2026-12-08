/**
 * Memory: what each personality remembers, the household's shared facts, and each personality's saved conversation.
 * Choose whose memory on the left (a select on a phone); its facts and conversation show on the right.
 */

import { h, replace, useStyle } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { call, describeError } from "../core/rpc.js";
import { avatarFor, personalityName, plural } from "../core/format.js";
import { button, field, iconButton, select } from "../ui/controls.js";
import { confirm, openSheet, toast } from "../ui/overlay.js";
import { actions, avatar, chip, empty, facts, notice, pageHeader, row, rows, section, skeleton } from "../ui/layout.js";

const HOUSEHOLD = "household";

/** Memory's own refusals, in words (memory_routes.py). */
const REASONS = Object.freeze({
  list_full: "That list is full. Remove a fact there first.",
  fact_not_found: "That fact is no longer there.",
  invalid_scope: "That list is no longer available.",
  memory_unavailable: "The robot could not read its memory. Try again.",
});

function explain(error) {
  return REASONS[error?.reason] || describeError(error);
}

function scopeName(scope) {
  return scope === HOUSEHOLD ? "Household" : personalityName(scope);
}

function savedOn(ms) {
  return new Date(ms).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

function scopeLead(scope, size = 40) {
  return scope === HOUSEHOLD
    ? h("span", { class: "row__icon memory__household", style: { width: `${size}px`, height: `${size}px` } }, icon("home", { size: 20 }))
    : avatar(avatarFor(scope), { size });
}

export async function mount({ root, signal, params }) {
  await useStyle("/static/deeplit_robotics/styles/pages/memory.css");

  let overview = null;
  let scope = params.get("scope") || "";
  let factsShown = [];
  let generation = 0;
  let busy = false;

  /* Whose memory: rows on a wide screen, a select on a phone. */
  const pickerNotice = notice();
  const pickerList = h("div", { class: "memory__picker-list" }, skeleton(5));
  const pickerSelectHome = h("div", { class: "memory__picker-select" });
  const picker = section(
    "Whose memory",
    { flush: true, id: "memory-picker" },
    h("div", { class: "memory__picker-notice" }, pickerNotice),
    pickerSelectHome,
    pickerList
  );

  /* Facts */
  const disabledNotice = notice();
  const factsTitle = h("h2", { class: "section__title", id: "memory-facts-title" }, "Facts");
  const factsDesc = h("p", { class: "section__desc" });
  const factsCount = h("span", { class: "memory__count mono", hidden: true });
  const clearButton = button("Clear facts", { variant: "danger", size: "sm", icon: "trash", onClick: onClear });
  clearButton.hidden = true;
  const factsNotice = notice();
  const factsBody = h("div", { class: "memory__facts" }, skeleton(4));
  const factsSection = h(
    "section",
    { class: "section section--flush memory__facts-section", "aria-labelledby": "memory-facts-title" },
    h(
      "div",
      { class: "section__head" },
      h("div", { class: "section__titles" }, factsTitle, factsDesc),
      h("div", { class: "section__actions memory__facts-actions" }, factsCount, clearButton)
    ),
    h("div", { class: "section__body" }, h("div", { class: "memory__facts-notice" }, factsNotice), factsBody)
  );

  /* Conversation (personalities only) */
  const conversationFacts = h("div");
  const forgetButton = button("Forget conversation", { variant: "danger", size: "sm", onClick: onForgetConversation });
  const conversationSection = section(
    "Conversation",
    {
      id: "memory-conversation",
      description:
        "Recent turns are saved word for word; older ones are kept as a short summary. Forgetting deletes both and starts a conversation in progress over. Facts are kept.",
    },
    conversationFacts,
    actions(forgetButton)
  );
  conversationSection.hidden = true;

  root.append(
    pageHeader("Memory", { lede: "What each personality remembers, and the household facts every personality knows." }),
    h("div", { class: "memory__disabled" }, disabledNotice),
    h("div", { class: "memory" }, h("aside", { class: "memory__side" }, picker), h("div", { class: "memory__main" }, factsSection, conversationSection))
  );

  await refresh();

  /* Loading */

  async function refresh() {
    const mine = ++generation;
    let nextOverview = null;
    try {
      nextOverview = await call("memory.overview");
    } catch (error) {
      if (mine !== generation || signal.aborted) return;
      pickerNotice.show(`Could not load whose memory there is: ${explain(error)}`, "danger");
      replace(pickerList);
      replace(pickerSelectHome);
    }
    if (mine !== generation || signal.aborted) return;
    if (nextOverview) {
      const known = new Set([HOUSEHOLD, ...nextOverview.personalities.map((entry) => entry.name)]);
      scope = known.has(scope) ? scope : nextOverview.active;
      overview = nextOverview;
      pickerNotice.clear();
      renderPicker();
    }
    if (!scope) {
      replace(factsBody);
      factsNotice.show("Choose whose memory to see once the list loads. Reload the page to try again.", "warning");
      return;
    }
    renderScopeHead();
    let list = null;
    try {
      list = await call("memory.list", { scope });
    } catch (error) {
      if (mine !== generation || signal.aborted) return;
      factsNotice.show(`Could not load the facts: ${explain(error)}`, "danger");
      replace(factsBody);
      clearButton.hidden = true;
      factsCount.hidden = true;
      return;
    }
    if (mine !== generation || signal.aborted) return;
    factsNotice.clear();
    renderFacts(list.facts || [], list.max_facts ?? overview?.max_facts);
  }

  /* Rendering */

  function personalityInfo(name) {
    return overview?.personalities.find((entry) => entry.name === name) || null;
  }

  /** Household first, then the personality talking now, then the others as the robot lists them. */
  function orderedScopes() {
    const people = [...overview.personalities].sort((a, b) => Number(b.active) - Number(a.active));
    return [{ name: HOUSEHOLD, facts: overview.household.facts }, ...people];
  }

  function scopeMeta(entry) {
    if (entry.name === HOUSEHOLD) return `${plural(entry.facts, "fact")}, known to every personality`;
    const parts = [plural(entry.facts, "fact")];
    if (entry.turns) parts.push(plural(entry.turns, "turn"));
    return parts.join(", ");
  }

  function renderPicker() {
    disabledNotice[overview.enabled ? "clear" : "show"](
      "Long-term memory is turned off: nothing new is saved and nothing is given to the personalities.",
      "warning"
    );
    const entries = orderedScopes();
    replace(
      pickerList,
      rows(
        ...entries.map((entry) =>
          row({
            lead: scopeLead(entry.name, 36),
            title: scopeName(entry.name),
            meta: scopeMeta(entry),
            trailing: entry.active ? chip("Talking now", { tone: "accent" }) : null,
            current: entry.name === scope,
            onClick: () => choose(entry.name),
          })
        )
      )
    );
    const picked = select(
      entries.map((entry) => ({
        value: entry.name,
        label: `${scopeName(entry.name)}${entry.active ? ", talking now" : ""} (${plural(entry.facts, "fact")})`,
      })),
      { value: scope }
    );
    picked.control.addEventListener("change", () => choose(picked.control.value));
    replace(pickerSelectHome, field("Whose memory", picked));
  }

  function renderScopeHead() {
    const name = scopeName(scope);
    if (scope === HOUSEHOLD) {
      factsTitle.textContent = "Household facts";
      factsDesc.textContent = "Facts about the household and the people in it. Every personality knows these.";
    } else {
      factsTitle.textContent = `${name}'s facts`;
      factsDesc.textContent = `What ${name} has learned and saved. Only ${name} knows these; household facts are shared.`;
    }
    const info = scope === HOUSEHOLD ? null : personalityInfo(scope);
    conversationSection.hidden = scope === HOUSEHOLD;
    if (scope !== HOUSEHOLD) {
      const turns = info?.turns || 0;
      replace(
        conversationFacts,
        facts([
          [
            "Recent turns",
            turns
              ? h("span", {}, h("span", { class: "mono" }, String(turns)), turns === 1 ? " turn saved word for word" : " turns saved word for word")
              : "None saved yet",
          ],
          ["Older conversation", info?.has_summary ? "Kept as a summary" : "No summary yet"],
        ])
      );
      forgetButton.disabled = !info || (turns === 0 && !info.has_summary);
      forgetButton.title = forgetButton.disabled ? `${name} has no saved conversation.` : "";
    }
  }

  function renderFacts(list, max) {
    factsShown = list;
    const factScope = scope; // the list these came from, even if the choice changes before a button is pressed
    clearButton.hidden = list.length === 0;
    factsCount.hidden = list.length === 0;
    factsCount.textContent = max ? `${list.length} / ${max}` : String(list.length);
    factsCount.title = max ? `${plural(list.length, "fact")} of at most ${max}` : "";
    if (!list.length) {
      replace(factsBody, emptyFacts());
      return;
    }
    replace(
      factsBody,
      rows(
        ...list.map((fact) => {
          const moveButton = iconButton("move", "Move to another list", { variant: "ghost", size: 18 });
          const removeButton = iconButton("trash", "Remove this fact", { variant: "ghost", size: 18 });
          moveButton.addEventListener("click", () => openMove(fact, factScope, moveButton));
          removeButton.addEventListener("click", () =>
            run(
              () => call("memory.forget", { id: fact.id, scope: factScope }),
              (result) => (result?.removed ? "Fact removed." : "That fact was already gone."),
              removeButton
            )
          );
          const item = row({
            title: h("span", { dir: "auto" }, fact.text),
            meta: `Saved ${savedOn(fact.createdAt)}`,
            trailing: [moveButton, removeButton],
          });
          item.classList.add("memory__fact");
          return item;
        })
      )
    );
  }

  function emptyFacts() {
    if (scope === HOUSEHOLD) {
      return h(
        "div",
        { class: "memory__empty" },
        empty({
          icon: "home",
          title: "No household facts yet",
          text: "Ask Reachy Mini to remember something for everyone, such as “Remember that our dog is called Pip.” You can also move a personality's fact here.",
        })
      );
    }
    const name = scopeName(scope);
    return h(
      "div",
      { class: "memory__empty" },
      empty({
        icon: "memory",
        title: `${name} has no saved facts yet`,
        text: `Ask Reachy Mini to remember something while talking to ${name}, such as “Remember that I take my coffee black.” It appears here.`,
      })
    );
  }

  /* Actions */

  function choose(next) {
    if (next === scope || busy) return;
    scope = next;
    history.replaceState(null, "", `#/memory?${new URLSearchParams({ scope })}`);
    factsNotice.clear();
    replace(factsBody, skeleton(3));
    if (overview) renderPicker();
    void refresh();
  }

  async function run(action, done, control) {
    if (busy) return;
    busy = true;
    factsSection.setAttribute("aria-busy", "true");
    if (control) control.disabled = true;
    try {
      const result = await action();
      toast(typeof done === "function" ? done(result) : done, { tone: "success" });
    } catch (error) {
      toast(`That did not work: ${explain(error)}`, { tone: "danger" });
    } finally {
      busy = false;
      factsSection.removeAttribute("aria-busy");
      if (control?.isConnected) control.disabled = false;
      await refresh();
    }
  }

  function openMove(fact, from, opener) {
    if (busy || !overview) return;
    const targets = orderedScopes().filter((entry) => entry.name !== from);
    const max = overview.max_facts;
    const sheet = openSheet({
      title: "Move this fact",
      description: fact.text,
      content: h(
        "div",
        { class: "memory__move" },
        rows(
          ...targets.map((entry) => {
            const full = max != null && entry.facts >= max;
            const item = row({
              lead: scopeLead(entry.name, 36),
              title: scopeName(entry.name),
              meta: full ? "Full: remove a fact there first" : entry.name === HOUSEHOLD ? "Every personality will know it" : `Only ${scopeName(entry.name)} will know it`,
              trailing: icon("chevron-right", { size: 18 }),
              onClick: () => {
                sheet.close(entry.name);
              },
            });
            if (full) item.querySelector(".row__target").disabled = true;
            return item;
          })
        )
      ),
      signal,
    });
    sheet.closed.then((target) => {
      opener.focus();
      if (!target) return;
      run(() => call("memory.move", { id: fact.id, from, to: target }), `Moved to ${scopeName(target)}.`, opener);
    });
  }

  async function onClear() {
    const name = scopeName(scope);
    const target = scope;
    const ok = await confirm({
      title: scope === HOUSEHOLD ? "Clear the household facts?" : `Clear ${name}'s facts?`,
      message:
        scope === HOUSEHOLD
          ? `All ${plural(factsShown.length, "household fact")} are deleted. No personality will know them any more.`
          : `${name} forgets all ${plural(factsShown.length, "fact")} it saved. Household facts stay.`,
      confirmLabel: "Clear facts",
      danger: true,
      signal,
    });
    if (ok) run(() => call("memory.clear", { scope: target }), "Facts cleared.", clearButton);
  }

  async function onForgetConversation() {
    const name = scopeName(scope);
    const target = scope;
    const ok = await confirm({
      title: `Forget ${name}'s conversation?`,
      message: "Its saved turns and their summary are deleted, and a conversation in progress starts over. Facts are kept.",
      confirmLabel: "Forget conversation",
      danger: true,
      signal,
    });
    if (!ok) return;
    forgetButton.setBusy(true, "Forgetting");
    await run(
      () => call("memory.forget_conversation", { scope: target }),
      (result) => (result?.restarted ? "Conversation forgotten. The conversation starts over." : "Conversation forgotten."),
      null
    );
    forgetButton.setBusy(false);
    renderScopeHead();
  }
}
