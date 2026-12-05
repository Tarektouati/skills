const store = new Map();

function cacheKey(query) {
  return query;
}

export function getCached(query) {
  return store.get(cacheKey(query));
}

export function setCached(query, results) {
  store.set(cacheKey(query), results);
}
