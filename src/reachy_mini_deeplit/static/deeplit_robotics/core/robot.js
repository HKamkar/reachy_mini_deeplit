/**
 * App-wide robot state that outlives pages: the accessory on the NFC reader and the active personality.
 * Pages read these observables; nothing else polls the robot for them.
 */

import { call, connection, listen, whenQuiet } from "./rpc.js";
import { observable } from "./store.js";
import { personalityName } from "./format.js";

/** {state: "unavailable" | "none" | "blank" | "known" | "unknown", personality} */
export const accessory = observable({ state: "unavailable", personality: null });
/** {current, startup, locked} from personalities.list, or null before the first answer. */
export const personality = observable(null);

export function isOnReader(value) {
  return ["blank", "known", "unknown"].includes(value?.state);
}

/** What to say when an accessory is put on or taken off; null when nothing worth saying changed. */
export function accessoryChange(prev, next) {
  if (prev.state === "unavailable" || next.state === "unavailable") return null;
  const was = isOnReader(prev);
  if (!isOnReader(next)) return was ? "Accessory removed" : null;
  if (was && prev.state === next.state && prev.personality === next.personality) return null;
  if (next.state === "known") return `Accessory: ${personalityName(next.personality)}`;
  return next.state === "blank" ? "Blank accessory" : "Unrecognized accessory";
}

export async function refreshPersonality() {
  try {
    const data = await call("personalities.list");
    if (data?.current) {
      personality.set({ current: data.current, startup: data.startup || "default", locked: Boolean(data.locked) });
    }
    return data;
  } catch {
    return null;
  }
}

async function refreshAccessory() {
  try {
    const status = await call("rfid.status");
    accessory.set(status?.accessory || { state: "unavailable", personality: null });
  } catch {
    // keep the last known state
  }
}

export function startRobotState() {
  listen("rfid.tag", (payload) => payload?.accessory && accessory.set(payload.accessory));
  listen("conversation.personality", () => void refreshPersonality());
  // Every (re)connection reads the state again: the app may have restarted with another personality.
  connection.watch((state) => {
    if (state !== "online") return;
    void refreshPersonality();
    // Asking the reader can take a second without one (it waits for an answer), and the robot answers calls in
    // turn: ask once the page's own calls are answered, so the page never waits behind it.
    void whenQuiet().then(refreshAccessory);
  });
}
