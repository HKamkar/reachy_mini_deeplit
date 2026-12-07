/** Memory page: what each personality remembers, the household's shared facts, and saved conversations. */

import { describeError } from "../js/api.js";
import { h, prettifyProfileName } from "../js/ui.js";
import { confirmDialog } from "../js/components/confirm-dialog.js";
import {
  clearMemoryFacts,
  forgetConversation,
  forgetMemoryFact,
  getMemoryOverview,
  listMemoryFacts,
  moveMemoryFact,
} from "./api.js";
import { ROUTES } from "./constants.js";
import { confirmForgetConversation, plural, setStatus } from "./ui.js";

const HOUSEHOLD = "household";

function scopeLabel(scope) {
  return scope === HOUSEHOLD ? "Household" : prettifyProfileName(scope);
}

function formatDate(ms) {
  return new Date(ms).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export async function mountMemoryView({ outlet, signal, searchParams, replaceRoute }) {
  let overview = null;
  let scope = searchParams.get("scope") || "";
  // A slower, older refresh must not overwrite a newer one; and one action at a time.
  let refreshGeneration = 0;
  let busy = false;

  const scopeSelect = h("select", { class: "settings-select", name: "memory_scope", "aria-label": "Whose memory" });
  const notice = h("p", { class: "settings-hint", hidden: true });
  const summaryLine = h("p", { class: "settings-hint" });
  const factsList = h("ul", { class: "memory-facts", "aria-live": "polite" });
  const status = h("p", { class: "settings-status", role: "status", "aria-live": "polite" });
  const clearFactsButton = h("button", { type: "button", class: "btn btn--secondary" }, "Clear facts");
  const forgetConversationButton = h("button", { type: "button", class: "btn btn--secondary" }, "Forget conversation");

  const view = h(
    "section",
    { class: "view view--memory" },
    h(
      "header",
      { class: "view-header" },
      h("h1", { class: "view-title" }, "Memory"),
      h(
        "p",
        { class: "view-subtitle" },
        "What each personality remembers, and the household facts every personality knows."
      )
    ),
    h(
      "section",
      { class: "settings-section" },
      h(
        "div",
        { class: "settings-form" },
        h("label", { class: "settings-field" }, h("span", { class: "settings-label" }, "Whose memory"), scopeSelect),
        notice,
        summaryLine
      )
    ),
    h(
      "section",
      { class: "settings-section" },
      h("h2", { class: "settings-section-title" }, "Facts"),
      h(
        "div",
        { class: "settings-form" },
        factsList,
        h("div", { class: "settings-actions memory-actions" }, clearFactsButton, forgetConversationButton),
        status
      )
    )
  );
  outlet.replaceChildren(view);

  function personalityInfo(name) {
    return overview?.personalities.find((entry) => entry.name === name) || null;
  }

  function renderScopes() {
    const options = [
      h("option", { value: HOUSEHOLD }, `Household (${plural(overview.household.facts, "fact")})`),
      ...overview.personalities.map((entry) =>
        h(
          "option",
          { value: entry.name },
          `${scopeLabel(entry.name)}${entry.active ? ", talking now" : ""} (${plural(entry.facts, "fact")})`
        )
      ),
    ];
    scopeSelect.replaceChildren(...options);
    scopeSelect.value = scope;
    notice.hidden = overview.enabled;
    notice.textContent = overview.enabled
      ? ""
      : "Long-term memory is turned off: nothing new is saved and nothing is given to the personalities.";
  }

  function renderSummary() {
    if (scope === HOUSEHOLD) {
      summaryLine.textContent = "Facts about the household and the people in it. Every personality knows these.";
      forgetConversationButton.hidden = true;
      return;
    }
    const info = personalityInfo(scope);
    const turns = info?.turns || 0;
    const parts = [`${plural(turns, "recent turn")} saved word for word`];
    parts.push(info?.has_summary ? "older conversation kept as a summary" : "no summary yet");
    summaryLine.textContent = `Conversation: ${parts.join(", ")}.`;
    forgetConversationButton.hidden = false;
    forgetConversationButton.disabled = turns === 0 && !info?.has_summary;
  }

  function moveTargets() {
    const names = [HOUSEHOLD, ...overview.personalities.map((entry) => entry.name)];
    return names.filter((name) => name !== scope);
  }

  function renderFacts(facts) {
    // The list these facts came from, even if the picker changes before a button is pressed.
    const factScope = scope;
    clearFactsButton.disabled = facts.length === 0;
    if (!facts.length) {
      factsList.replaceChildren(h("li", { class: "settings-hint" }, `${scopeLabel(scope)} has no saved facts yet.`));
      return;
    }
    factsList.replaceChildren(
      ...facts.map((fact) => {
        const moveSelect = h(
          "select",
          { class: "settings-select memory-fact__move", "aria-label": `Move "${fact.text}" to` },
          h("option", { value: "" }, "Move to…"),
          ...moveTargets().map((name) => h("option", { value: name }, scopeLabel(name)))
        );
        moveSelect.addEventListener("change", () => {
          const target = moveSelect.value;
          if (target) run(() => moveMemoryFact(fact.id, factScope, target), () => `Moved to ${scopeLabel(target)}.`);
        });
        const removeButton = h(
          "button",
          { type: "button", class: "btn btn--ghost", "aria-label": `Remove "${fact.text}"` },
          "Remove"
        );
        removeButton.addEventListener("click", () =>
          run(
            () => forgetMemoryFact(fact.id, factScope),
            (result) => (result?.removed ? "Fact removed." : "That fact was already gone.")
          )
        );
        return h(
          "li",
          { class: "memory-fact" },
          h("p", { class: "memory-fact__text", dir: "auto" }, fact.text),
          h(
            "div",
            { class: "memory-fact__row" },
            h("span", { class: "settings-hint" }, `Saved ${formatDate(fact.createdAt)}`),
            h("div", { class: "memory-fact__actions" }, moveSelect, removeButton)
          )
        );
      })
    );
  }

  async function refresh() {
    const generation = ++refreshGeneration;
    const nextOverview = await getMemoryOverview();
    const known = new Set([HOUSEHOLD, ...nextOverview.personalities.map((entry) => entry.name)]);
    const nextScope = known.has(scope) ? scope : nextOverview.active;
    const { facts } = await listMemoryFacts(nextScope);
    if (generation !== refreshGeneration) return;
    overview = nextOverview;
    scope = nextScope;
    renderScopes();
    renderSummary();
    renderFacts(facts);
  }

  async function run(action, describeDone) {
    if (busy) return;
    busy = true;
    view.setAttribute("aria-busy", "true");
    try {
      const result = await action();
      await refresh();
      setStatus(status, typeof describeDone === "function" ? describeDone(result) : describeDone);
    } catch (error) {
      setStatus(status, `Failed: ${describeError(error)}`, true);
      await refresh().catch(() => {});
    } finally {
      busy = false;
      view.removeAttribute("aria-busy");
    }
  }

  scopeSelect.addEventListener("change", () => {
    scope = scopeSelect.value;
    replaceRoute(`${ROUTES.MEMORY}?${new URLSearchParams({ scope })}`);
    setStatus(status, "");
    refresh().catch((error) => setStatus(status, `Could not load memory: ${describeError(error)}`, true));
  });

  clearFactsButton.addEventListener("click", async () => {
    const confirmed = await confirmDialog({
      title: `Clear ${scopeLabel(scope)}'s facts?`,
      message:
        scope === HOUSEHOLD
          ? "No personality will know these household facts any more."
          : `${scopeLabel(scope)} forgets every fact it saved. Household facts stay.`,
      confirmLabel: "Clear facts",
      danger: true,
      signal,
    });
    if (confirmed) run(() => clearMemoryFacts(scope), "Facts cleared.");
  });

  forgetConversationButton.addEventListener("click", async () => {
    if (await confirmForgetConversation({ name: scopeLabel(scope), signal })) {
      run(() => forgetConversation(scope), "Conversation forgotten.");
    }
  });

  try {
    await refresh();
  } catch (error) {
    setStatus(status, `Could not load memory: ${describeError(error)}`, true);
  }
}
