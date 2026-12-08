/** A tiny observable value: the app's shared state (connection, robot status, personality) lives in these. */

export function observable(initial) {
  let value = initial;
  const listeners = new Set();
  return {
    get: () => value,
    set(next) {
      if (Object.is(next, value)) return;
      value = next;
      for (const listener of [...listeners]) listener(value);
    },
    /** Call `listener` now and on every change; stops when `signal` aborts. Returns an unsubscribe function. */
    watch(listener, signal) {
      listeners.add(listener);
      listener(value);
      const stop = () => listeners.delete(listener);
      signal?.addEventListener("abort", stop, { once: true });
      return stop;
    },
  };
}
