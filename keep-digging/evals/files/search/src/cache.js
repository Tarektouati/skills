// In-memory cache of search results, keyed by normalized query. Entries expire after
// 60s, which matches the Cache-Control max-age the /search endpoint sends.
const TTL_MS = 60_000;
const entries = new Map();

export const cache = {
  get(key) {
    const entry = entries.get(key);
    if (!entry) return undefined;
    if (Date.now() - entry.at > TTL_MS) {
      entries.delete(key);
      return undefined;
    }
    return entry.value;
  },
  set(key, value) {
    entries.set(key, { value, at: Date.now() });
  },
};
