/**
 * Sign in: designed ahead of need, for when the robot is reached from outside the home or gets a lock.
 * No sign-in exists on the robot yet, so the form never sends anything: it says so, and says what works today.
 * When a sign-in method arrives, `signIn()` is the one place to connect it.
 */

import { h } from "../core/dom.js";
import { icon } from "../core/icons.js";
import { startTheme } from "../core/theme.js";
import { button, field, input } from "../ui/controls.js";
import { notice } from "../ui/layout.js";

const CODE_LENGTH = 6;

/** The future sign-in. Resolves with where to go, or rejects with a message for the person. */
async function signIn() {
  throw new Error("Sign-in is not switched on for this robot yet. On your home network, the robot's page opens without it.");
}

function mount(root) {
  startTheme();

  const code = input({ type: "text", placeholder: "000000", autocomplete: "one-time-code", inputmode: "numeric", name: "code" });
  code.classList.add("sign-in__code");
  code.maxLength = CODE_LENGTH;
  code.setAttribute("pattern", `[0-9]{${CODE_LENGTH}}`);
  code.setAttribute("aria-label", "Access code");
  const codeField = field("Access code", code, { hint: `The ${CODE_LENGTH}-digit code set for this robot.` });
  const submit = button("Sign in", { variant: "primary", type: "submit" });
  const status = notice();

  code.addEventListener("input", () => {
    const digits = code.value.replace(/\D/g, "").slice(0, CODE_LENGTH);
    if (digits !== code.value) code.value = digits;
    codeField.setError("");
  });

  const form = h(
    "form",
    { class: "sign-in__form", novalidate: true, onSubmit: onSubmit },
    codeField,
    submit,
    status
  );

  const remote = button("Continue with Hugging Face", {
    variant: "secondary",
    icon: "globe",
    onClick: () => status.show("Signing in from outside your home is not switched on for this robot yet.", "info"),
  });

  root.replaceChildren(
    h(
      "main",
      { class: "sign-in" },
      h(
        "section",
        { class: "sign-in__stage", "aria-hidden": "true" },
        h(
          "div",
          { class: "sign-in__rings" },
          h("span", { class: "sign-in__ring sign-in__ring--3" }),
          h("span", { class: "sign-in__ring sign-in__ring--2" }),
          h("span", { class: "sign-in__ring sign-in__ring--1" }),
          h("span", { class: "sign-in__core" }, h("img", { src: "/static/deeplit_robotics/img/symbol.svg", alt: "", width: 56, height: 56 }))
        ),
        h("p", { class: "sign-in__robot" }, "Reachy Mini")
      ),
      h(
        "section",
        { class: "sign-in__panel", "aria-labelledby": "sign-in-title" },
        h(
          "div",
          { class: "sign-in__brand" },
          h("span", { class: "sign-in__logo", role: "img", "aria-label": "deeplit®" }),
          h("span", { class: "sign-in__product" }, "Robotics")
        ),
        h("h1", { id: "sign-in-title" }, "Sign in to Reachy Mini"),
        h("p", { class: "sign-in__lede" }, "This robot asks who you are before anyone can talk to it or change it."),
        form,
        h("div", { class: "sign-in__divider", role: "separator" }, h("span", {}, "or")),
        remote,
        h(
          "p",
          { class: "sign-in__help" },
          icon("info", { size: 16 }),
          h("span", {}, "At home, the robot's page opens without signing in: ", h("a", { href: "http://reachy-mini.local:7860" }, "reachy-mini.local:7860"), ".")
        )
      )
    )
  );

  async function onSubmit(event) {
    event.preventDefault();
    status.clear();
    if (code.value.length !== CODE_LENGTH) {
      codeField.setError(`Enter all ${CODE_LENGTH} digits.`);
      code.focus();
      return;
    }
    submit.setBusy(true, "Signing in");
    try {
      const next = await signIn(code.value);
      location.href = next || "/";
    } catch (error) {
      status.show(error.message, "warning");
    } finally {
      submit.setBusy(false);
    }
  }

  queueMicrotask(() => code.focus());
}

mount(document.getElementById("sign-in"));
