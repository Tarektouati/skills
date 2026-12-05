import { getCached, setCached } from "./cache.js";

export async function search(query, filters = {}) {
  const hit = getCached(query);
  if (hit) return hit;
  const params = new URLSearchParams({ q: query, ...filters });
  const res = await fetch(`/api/search?${params}`);
  const results = await res.json();
  setCached(query, results);
  return results;
}
