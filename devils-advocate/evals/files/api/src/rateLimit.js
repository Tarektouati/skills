const WINDOW_MS = 60_000;
const LIMIT = 100;

// Request counters per user, kept in this process's memory.
const counters = new Map();

export function allowRequest(userId) {
  const now = Date.now();
  const entry = counters.get(userId);
  if (!entry || now - entry.start > WINDOW_MS) {
    counters.set(userId, { start: now, count: 1 });
    return true;
  }
  entry.count += 1;
  return entry.count <= LIMIT;
}
