# /search API contract

- `GET /search?q=<query>` returns up to 20 catalog items as JSON.
- Matching is case-insensitive: the catalog table uses the `utf8mb4_0900_ai_ci` collation,
  and leading/trailing whitespace is trimmed server-side. `Foo` and `foo` return identical
  results.
- Responses carry `Cache-Control: max-age=60`.
- Rate limit: 5 requests per second per client. Clients over the limit get `429` and are
  blocked for 10 seconds.
