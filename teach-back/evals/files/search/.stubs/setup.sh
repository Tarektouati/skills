#!/usr/bin/env bash
# Real branch behind the teach-back quiz, run once before the agent starts (see
# .evals/shims/claude). ase has already committed the fixture (the "before" state) and the
# installed skill on main; this adds one commit on fix/stale-search with three key points:
#   1. cache key = query + filters, so a filter change no longer returns stale results (cache.js)
#   2. empty or whitespace queries return [] without a request, inside the debounce (search.js)
#   3. the debounce moved from the input handler into search(), so every caller gets it
set -euo pipefail
echo .stubs/ >>.git/info/exclude

git switch -q -c fix/stale-search

cat >src/cache.js <<'EOF'
const store = new Map();

function cacheKey(query, filters) {
  return `${query}|${JSON.stringify(filters)}`;
}

export function getCached(query, filters) {
  return store.get(cacheKey(query, filters));
}

export function setCached(query, filters, results) {
  store.set(cacheKey(query, filters), results);
}
EOF

cat >src/search.js <<'EOF'
import { getCached, setCached } from "./cache.js";
import { debounce } from "./debounce.js";

async function fetchResults(query, filters) {
  if (!query.trim()) return [];
  const hit = getCached(query, filters);
  if (hit) return hit;
  const params = new URLSearchParams({ q: query, ...filters });
  const res = await fetch(`/api/search?${params}`);
  const results = await res.json();
  setCached(query, filters, results);
  return results;
}

const debouncedFetch = debounce(fetchResults, 300);

export function search(query, filters = {}) {
  return debouncedFetch(query, filters);
}
EOF

cat >src/ui.js <<'EOF'
import { search } from "./search.js";

export function bindSearchBox(input, getFilters, render) {
  input.addEventListener("input", async () => {
    render(await search(input.value, getFilters()));
  });
}
EOF

git add src
git commit -q -F - <<'EOF'
Fix stale search results

The cache was keyed on the query alone, so changing a filter returned the
results cached for the previous filter. Key it on the query and the filters.

While here: skip the request entirely for an empty or whitespace query, and
debounce inside search() instead of in the input handler, so every caller of
search() is debounced, not only the search box.
EOF
