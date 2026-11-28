// Queries are case- and whitespace-insensitive on the server (docs/search-api.md),
// so "Foo", " foo" and "FOO" must share one cache entry and one request.
export function normalize(query) {
  return query.trim().toLowerCase();
}
