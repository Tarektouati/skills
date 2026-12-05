# orders-api

HTTP API for orders. Runs as 3 instances behind the load balancer.

- `src/server.js`: routes and middleware.
- `src/session.js`: session token checks.
- `src/rateLimit.js`: per-client request limits.
- `docs/adr/`: architecture decisions.
