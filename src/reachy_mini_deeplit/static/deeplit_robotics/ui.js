/** Display helpers shared by Deeplit Robotics' pages and settings. */

import { confirmDialog } from "../js/components/confirm-dialog.js";

/** Show `message` in a `.settings-status` line, in red for a failure. */
export function setStatus(status, message, isError = false) {
  status.textContent = message;
  status.classList.toggle("is-error", isError);
}

export function plural(count, noun) {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

/** Ask before memory.forget_conversation; without a `name`, for the personality talking now. */
export function confirmForgetConversation({ name, signal }) {
  return confirmDialog({
    title: `Forget ${name ? `${name}'s` : "this"} conversation?`,
    message: "Its saved turns and their summary are deleted, and a conversation in progress starts over. Facts are kept.",
    confirmLabel: "Forget conversation",
    danger: true,
    signal,
  });
}
