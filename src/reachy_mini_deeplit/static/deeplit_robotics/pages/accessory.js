/**
 * Accessory: what the accessory on Reachy Mini's head carries (read by the NFC add-on), the personality it gives the
 * robot, and writing or erasing it. Without a reader, the page says what the feature needs instead.
 */

import { h, useStyle } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { call, connection, describeError, listen } from "../core/rpc.js";
import { avatarFor, personalityName } from "../core/format.js";
import { button, field, select, toggle } from "../ui/controls.js";
import { actions, avatar, chip, empty, facts, grid, notice, pageHeader, row, rows, section, skeleton, statusDot } from "../ui/layout.js";
import { openSheet } from "../ui/overlay.js";

const WRITE_TIMEOUT_MS = 60000;
const ON_READER = Object.freeze(["blank", "known", "unknown"]);
// The daemon's status error_code when no add-on is plugged in: a robot's ordinary state, not a fault.
const NO_BOARD = "NO_BOARD";

const COPY = Object.freeze({
  none: ["No accessory", "Place an accessory on Reachy Mini's head to see what it carries."],
  blank: ["Blank accessory", "It carries nothing yet. Link it to a personality, or ask Reachy Mini to invent one for it."],
  known: ["Linked accessory", "Reachy Mini takes on this personality while the accessory is on its head."],
  unknown: [
    "Unrecognized accessory",
    "It carries something this robot cannot use: a personality it does not have, or a tag written elsewhere.",
  ],
});

export async function mount({ root, signal }) {
  await useStyle("/static/deeplit_robotics/styles/pages/accessory.css");

  let status = null; // rfid.status / rfid.tag payload
  let choices = null; // personalities.list
  let busy = false;

  const content = h("div", { class: "accessory" }, skeletonParts());
  root.append(
    pageHeader("Accessory", {
      lede: "What the accessory on Reachy Mini's head carries, and the personality it gives the robot.",
    }),
    content
  );

  /* Link a personality: built once, shown while a reader is there. */
  const personaSelect = select([{ value: "", label: "Loading personalities" }]);
  personaSelect.control.disabled = true;
  const personaField = field("Personality", personaSelect, {
    hint: "The accessory carries the personality itself, so it means the same on any Reachy Mini. Linking again replaces what it carries.",
  });
  const linkButton = button("Link personality", { variant: "primary", icon: "accessory", onClick: link });
  const linkNotice = notice();
  const linkState = notice();
  const linkSection = section(
    "Link a personality",
    { id: "accessory-link", description: "Write a personality onto the accessory on the reader." },
    personaField,
    linkState,
    actions(linkButton),
    linkNotice
  );

  /* On the reader */
  const readerBody = h("div", { class: "accessory__reader" });
  const readerHead = h("div", { class: "accessory__head" });
  const readerSection = section("On the reader", { id: "accessory-reader" }, readerHead, readerBody);
  const actionNotice = notice();

  /* Data */
  listen("rfid.tag", (payload) => payload?.accessory && render(payload), signal);
  connection.watch((value) => value === "online" && status && refresh(), signal);
  loadChoices();
  refresh(true);

  async function refresh(first = false) {
    try {
      render(await call("rfid.status"));
    } catch (error) {
      if (signal.aborted || !first) return;
      content.replaceChildren(
        section(
          "On the reader",
          {},
          notice(`Could not ask the robot about its reader: ${describeError(error)}`, "danger"),
          actions(button("Try again", { size: "sm", icon: "refresh", onClick: () => refresh(true) }))
        )
      );
    }
  }

  async function loadChoices() {
    try {
      choices = await call("personalities.list");
      const names = choices?.choices || [];
      personaSelect.control.replaceChildren(
        ...(names.length
          ? names.map((name) => h("option", { value: name }, personalityName(name)))
          : [h("option", { value: "" }, "No personality to link")])
      );
      // Start on the personality running, so Link works as it is.
      if (names.includes(choices.current)) personaSelect.control.value = choices.current;
    } catch (error) {
      choices = { choices: [], error };
      personaSelect.control.replaceChildren(h("option", { value: "" }, "Personalities could not load"));
    }
    if (!signal.aborted) sync();
  }

  /* Rendering */

  function render(payload) {
    if (signal.aborted) return;
    status = payload;
    const state = payload?.accessory?.state || "unavailable";
    if (state === "unavailable") {
      content.replaceChildren(noReader(payload));
      return;
    }
    renderReader(payload);
    if (!content.contains(readerSection)) content.replaceChildren(grid(readerSection, linkSection));
    sync();
  }

  function renderReader(payload) {
    const accessory = payload.accessory;
    const state = ON_READER.includes(accessory.state) ? accessory.state : "none";
    const port = payload.port ? h("span", { class: "mono accessory__port" }, payload.port) : null;
    readerHead.replaceChildren(
      statusDot(state === "none" ? "Reader ready" : "Accessory on the reader", state === "none" ? "neutral" : "success"),
      port
    );

    const [title, text] = COPY[state];
    if (state === "none") {
      readerBody.replaceChildren(empty({ icon: "accessory", title, text }), actionNotice);
      readerBody.unlinkButton = readerBody.eraseButton = null;
      return;
    }

    const lead =
      state === "known"
        ? avatar(avatarFor(accessory.personality), { size: 56, alt: "" })
        : h("span", { class: ["accessory__tile", `accessory__tile--${state}`] }, icon(state === "blank" ? "accessory" : "alert", { size: 24 }));
    const label = state === "known" ? personalityName(accessory.personality) : title;
    const tag = rows(
      row({
        lead,
        title: label,
        meta: state === "known" ? title : null,
        trailing: state === "known" ? chip("Live", { tone: "accent", title: "Reachy Mini has this personality now" }) : null,
      })
    );

    const carries = state === "known" || state === "unknown";
    const unlinkButton = state === "known" ? button("Unlink personality", { variant: "ghost", size: "sm", onClick: unlink }) : null;
    const eraseButton = carries ? button("Erase content", { variant: "danger", size: "sm", icon: "trash", onClick: askErase }) : null;
    readerBody.replaceChildren(
      ...[
        tag,
        h("p", { class: "accessory__text" }, text),
        carries
          ? facts([
              state === "unknown" ? ["Personality", "None this robot knows"] : null,
              ["Written on the tag", accessory.content ? h("span", { class: "mono" }, accessory.content) : "Nothing readable"],
            ])
          : null,
        carries ? actions(unlinkButton, eraseButton) : null,
        actionNotice,
      ].filter(Boolean)
    );
    readerBody.unlinkButton = unlinkButton;
    readerBody.eraseButton = eraseButton;
  }

  /** What buttons can do follows the tag, the list of personalities, the lock and any write in progress. */
  function sync() {
    const state = status?.accessory?.state;
    const onReader = ON_READER.includes(state);
    const locked = Boolean(choices?.locked);
    const hasChoice = Boolean(personaSelect.control.value);
    personaSelect.control.disabled = busy || !choices || !(choices.choices || []).length;
    linkButton.disabled = busy || locked || !onReader || !hasChoice;
    if (readerBody.unlinkButton) readerBody.unlinkButton.disabled = busy || locked;
    if (readerBody.eraseButton) readerBody.eraseButton.disabled = busy || locked;
    content.toggleAttribute("aria-busy", busy);

    if (choices?.error) linkState.show(`Personalities could not load: ${describeError(choices.error)}`, "danger");
    else if (locked) linkState.show("Changing personality is locked on this robot.", "warning");
    else if (!onReader && status) linkState.show("Place an accessory on the reader first.", "info");
    else linkState.clear();
  }

  function noReader(payload) {
    const fault = payload?.error && payload?.error_code !== NO_BOARD ? payload.error : null;
    if (payload?.enabled === false) {
      // Switched off on purpose: the add-on is most likely fitted, so a store link would only be noise.
      return section(
        "NFC reader turned off",
        {},
        empty({
          icon: "power",
          title: "Reachy Mini cannot read accessories",
          text: "The NFC reader is switched off. Turn it back on in the NFC reader settings of the Reachy Mini app.",
        })
      );
    }
    const storeNotice = notice();
    const storeButton = button("Get the NFC add-on", {
      variant: "primary",
      icon: "external",
      onClick: () => openStore(storeButton, storeNotice),
    });
    return grid(
      section(
        "What the accessory feature needs",
        { description: "No NFC reader answers on this robot." },
        h(
          "p",
          { class: "accessory__text" },
          "Accessories are read by the Reachy Mini NFC add-on. Fit it to give a personality to a hat or any other object: " +
            "Reachy Mini takes that personality on as soon as the object is on its head, and goes back when it is taken off."
        ),
        actions(storeButton),
        storeNotice,
        fault ? notice(`Reachy Mini could not check its accessory reader. If the NFC add-on is fitted, restart the robot and open this page again. (${fault})`, "warning") : null
      ),
      section(
        "How it works",
        {},
        h(
          "ol",
          { class: "accessory__steps" },
          h("li", {}, h("strong", {}, "Fit the add-on. "), "Reachy Mini finds the reader by itself, no restart needed."),
          h("li", {}, h("strong", {}, "Place an accessory. "), "A blank one can be linked here, or Reachy Mini invents a personality for it."),
          h("li", {}, h("strong", {}, "Swap personalities. "), "Put an accessory on and the robot becomes its personality.")
        )
      )
    );
  }

  /* Actions */

  async function link() {
    const personality = personaSelect.control.value;
    if (busy || !personality) return;
    await write(linkButton, "Linking", linkNotice, async () => {
      const result = await call("rfid.link_tag", { personality }, { timeoutMs: WRITE_TIMEOUT_MS });
      return result?.written
        ? `Accessory linked to ${personalityName(personality)}.`
        : `This accessory already carries ${personalityName(personality)}.`;
    });
  }

  // A quick erase, without the question Erase content asks: the personality can be linked again in one tap.
  async function unlink() {
    await write(readerBody.unlinkButton, "Unlinking", actionNotice, async () => {
      await call("rfid.erase", { full: false }, { timeoutMs: WRITE_TIMEOUT_MS });
      return "Personality unlinked. The accessory is blank again.";
    });
  }

  async function askErase() {
    const full = toggle("Erase the whole tag", {
      description: "Also clears content not written as a personality, page by page. Takes a few seconds.",
    });
    const cancel = button("Cancel", { variant: "ghost", onClick: () => sheet.close(false) });
    const erase = button("Erase", { variant: "danger", icon: "trash", onClick: () => sheet.close(true) });
    const sheet = openSheet({
      title: "Erase this accessory?",
      description: "It carries nothing afterwards, and Reachy Mini stops changing personality for it.",
      content: full,
      footer: [cancel, erase],
      signal,
    });
    queueMicrotask(() => cancel.focus());
    if (!(await sheet.closed)) return;
    const whole = full.control.getAttribute("aria-checked") === "true";
    await write(readerBody.eraseButton, "Erasing", actionNotice, async () => {
      await call("rfid.erase", { full: whole }, { timeoutMs: WRITE_TIMEOUT_MS });
      return "Accessory erased.";
    });
  }

  /** One write at a time: everything waits, the accessory must stay on the reader. */
  async function write(target, busyWord, where, run) {
    if (busy) return;
    busy = true;
    sync();
    target?.setBusy(true, busyWord);
    where.show(`${busyWord}. Keep the accessory on the reader.`, "busy");
    try {
      where.show(await run(), "success");
    } catch (error) {
      where.show(describeError(error), "danger");
    } finally {
      busy = false;
      target?.setBusy(false);
      await refresh();
      sync();
    }
  }

  // The control app's webview ignores new windows, so the robot's app opens the store itself; with no browser on its
  // computer, this page tries, and shows the address last.
  async function openStore(target, where) {
    target.setBusy(true, "Opening");
    let store = null;
    let failure = null;
    try {
      store = await call("rfid.open_add_on_store");
    } catch (error) {
      failure = describeError(error);
    } finally {
      target.setBusy(false);
    }
    if (store?.opened) return where.show("The store opened in a browser.", "success");
    const opened = store?.url ? window.open(store.url, "_blank") : null;
    if (opened) {
      opened.opener = null;
      return where.show("The store opened in a new tab.", "success");
    }
    if (store?.url) {
      where.show("Open this address in a browser:", "info");
      where.append(" ", h("a", { href: store.url, target: "_blank", rel: "noopener", class: "accessory__store" }, store.url));
    } else {
      where.show(`The store could not be opened: ${failure || "the robot gave no address"}.`, "danger");
    }
  }

  function skeletonParts() {
    return grid(section("On the reader", {}, skeleton(3)), section("Link a personality", {}, skeleton(2)));
  }
}
