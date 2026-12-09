/**
 * The robot connection: JSON-RPC 2.0 over one WebSocket (/rpc), shared by every page.
 *
 * It connects at boot and keeps reconnecting (backing off to 5 s) for as long as the page is open, so a page opened
 * while the app is still starting simply waits. `call` waits for the connection (up to `waitMs`) instead of failing
 * at once; `connection` tells the shell what to show.
 */

import { observable } from "./store.js";

const URL = `${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}/rpc`;
const CALL_TIMEOUT_MS = 10000;
const CONNECT_WAIT_MS = 30000;
const BACKOFF_MS = [500, 1000, 2000, 3000, 5000];

/** "connecting" (never connected yet), "online", "offline" (lost; retrying). */
export const connection = observable("connecting");

export class RpcError extends Error {
  constructor(message, reason, data = {}) {
    super(message || reason || "Request failed");
    this.reason = reason;
    this.data = data;
  }
}

let socket = null;
let attempt = 0;
let counter = 0;
const pending = new Map();
const subscribers = new Map();
const waiters = new Set();

function open() {
  if (socket) return;
  const ws = new WebSocket(URL);
  socket = ws;
  ws.addEventListener("open", () => {
    attempt = 0;
    connection.set("online");
    for (const resolve of waiters) resolve();
    waiters.clear();
  });
  ws.addEventListener("message", (event) => {
    let message;
    try {
      message = JSON.parse(event.data);
    } catch {
      return;
    }
    receive(message);
  });
  ws.addEventListener("close", () => {
    socket = null;
    for (const entry of pending.values()) {
      clearTimeout(entry.timer);
      entry.reject(new RpcError("The connection to the robot closed.", "disconnected"));
    }
    pending.clear();
    noteQuiet();
    if (connection.get() === "online") connection.set("offline");
    const delay = BACKOFF_MS[Math.min(attempt, BACKOFF_MS.length - 1)];
    attempt += 1;
    setTimeout(open, delay);
  });
}

function receive(message) {
  if (message.id != null && ("result" in message || "error" in message)) {
    const entry = pending.get(message.id);
    if (!entry) return;
    pending.delete(message.id);
    clearTimeout(entry.timer);
    noteQuiet();
    if (message.error) {
      const data = message.error.data || {};
      entry.reject(new RpcError(message.error.message, data.reason, data));
    } else {
      entry.resolve(message.result);
    }
    return;
  }
  if (typeof message.method !== "string") return;
  for (const listener of subscribers.get(message.method) || []) {
    try {
      listener(message.params || {});
    } catch (error) {
      console.error(`${message.method} listener failed`, error);
    }
  }
}

function whenOnline(waitMs) {
  if (socket?.readyState === WebSocket.OPEN) return Promise.resolve();
  open();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      waiters.delete(done);
      reject(new RpcError("The robot is not answering. Is the app running on it?", "disconnected"));
    }, waitMs);
    const done = () => {
      clearTimeout(timer);
      resolve();
    };
    waiters.add(done);
  });
}

/** Call a method; waits for the connection first. Rejects with RpcError. */
export async function call(method, params = {}, { timeoutMs = CALL_TIMEOUT_MS, waitMs = CONNECT_WAIT_MS } = {}) {
  await whenOnline(waitMs);
  counter += 1;
  const id = `app-${counter}`;
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      pending.delete(id);
      noteQuiet();
      reject(new RpcError("The robot took too long to answer.", "timeout"));
    }, timeoutMs);
    pending.set(id, { resolve, reject, timer });
    noteQuiet();
    socket.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
  });
}

/**
 * Resolves once no call has been waiting for 300 ms (or after `maxMs` at most). The robot answers one connection's
 * calls strictly in turn (Pollen's JsonRpcServer), so a slow call holds up every call behind it: background checks
 * wait for this, and a page's own calls go first.
 */
export function whenQuiet({ maxMs = 4000 } = {}) {
  return new Promise((resolve) => {
    const done = () => {
      clearTimeout(cap);
      quietWaiters.delete(done);
      resolve();
    };
    const cap = setTimeout(done, maxMs);
    quietWaiters.add(done);
    noteQuiet();
  });
}

const quietWaiters = new Set();
let quietTimer = 0;
/** Called whenever the number of waiting calls changes: arms the quiet timer when none is left. */
function noteQuiet() {
  clearTimeout(quietTimer);
  if (pending.size || !quietWaiters.size) return;
  quietTimer = setTimeout(() => [...quietWaiters].forEach((done) => done()), 300);
}

/** Listen to a pushed event (e.g. conversation.level); ends with `signal`. Returns an unsubscribe function. */
export function listen(method, listener, signal) {
  if (!subscribers.has(method)) subscribers.set(method, new Set());
  subscribers.get(method).add(listener);
  open();
  const stop = () => subscribers.get(method)?.delete(listener);
  signal?.addEventListener("abort", stop, { once: true });
  return stop;
}

/** Start connecting at boot. */
export function connect() {
  open();
}

/** Copy for a failed call: the robot's own reasons in words, else its message. */
const REASONS = Object.freeze({
  disconnected: "The robot is not answering. Is the app running on it?",
  timeout: "The robot took too long to answer. Try again.",
  loop_unavailable: "The robot is still starting. Try again in a moment.",
  invalid_backend: "Unknown connection selected.",
  empty_hf_host: "Enter a host.",
  invalid_hf_host: "That host does not look right.",
  invalid_hf_port: "That port does not look right.",
  invalid_hf_mode: "Unknown connection mode.",
  missing_hf_session_url: "Could not reach the hosted service. Check that it is running.",
  missing_services_config: "Add the deeplit® Robotics services address and API key first (Settings).",
  invalid_name: "Enter a valid name.",
  invalid_instructions: "Write the personality's instructions.",
  profile_exists: "A personality with this name already exists.",
  invalid_tool_selection: "One or more selected tools are no longer available.",
  unknown_profile: "That personality is no longer available.",
  missing_voice: "Choose a voice first.",
  voice_save_unavailable: "Saving a voice is not available right now.",
  profile_locked: "Changing personality is locked on this robot.",
  profile_in_use: "This personality is active or starts with the robot. Switch to another one first.",
  not_deletable: "This personality cannot be deleted.",
  tool_space_not_installed: "That tool source is no longer installed.",
});

export function describeError(error) {
  return REASONS[error?.reason] || error?.data?.detail || error?.message || String(error);
}
