/** The conversation panel's Clear button: forgets the conversation of the personality talking now. */

import { describeError } from "../js/api.js";
import { h } from "../js/ui.js";
import { forgetConversation } from "./api.js";
import { confirmForgetConversation } from "./ui.js";

const TRASH_ICON =
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" ' +
  'stroke-linejoin="round" aria-hidden="true"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>';

/** Put the button in the Talk view's panel title row; `signal` ends with the view. */
export function addClearButton(view, signal) {
  const title = view.querySelector("#talk-log .talk-log__title");
  if (!title) throw new Error("#talk-log .talk-log__title not found");
  const button = h("button", {
    type: "button",
    class: "talk-log__clear",
    title: "Clear the conversation",
    "aria-label": "Clear the conversation",
    html: TRASH_ICON,
  });
  const error = h("p", { class: "settings-status is-error talk-log__error", role: "status", hidden: true });
  button.addEventListener("click", async () => {
    if (!(await confirmForgetConversation({ signal }))) return;
    button.disabled = true;
    error.hidden = true;
    try {
      // The app clears every open panel (conversation.cleared) once the conversation is gone.
      await forgetConversation();
    } catch (failure) {
      error.textContent = `Could not clear: ${describeError(failure)}`;
      error.hidden = false;
    } finally {
      button.disabled = false;
    }
  });
  title.after(button, error);
}
