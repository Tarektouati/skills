import { debounce } from "./debounce.js";
import { normalize } from "./normalize.js";
import { cache } from "./cache.js";

// 300ms keeps a fast typist under the API's per-client rate limit (docs/search-api.md).
const DEBOUNCE_MS = 300;

async function fetchResults(query) {
  const key = normalize(query);
  if (key === "") return [];
  const hit = cache.get(key);
  if (hit) return hit;
  const res = await fetch(`/search?q=${encodeURIComponent(key)}`);
  const results = await res.json();
  cache.set(key, results);
  return results;
}

export const onInput = debounce((event, render) => {
  fetchResults(event.target.value).then(render);
}, DEBOUNCE_MS);
