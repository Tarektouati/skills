# 2. Stateless API with JWT sessions

Status: Proposed

## Context

Sticky sessions (ADR 0001) make autoscaling uneven: new instances get almost no traffic
until old sessions expire, and a failing instance logs out everyone pinned to it.

## Decision

- The API holds no per-instance state. Every request carries everything needed to serve it.
- Sessions become signed JWTs with a 24-hour expiry, checked on each request with the shared
  secret. There is no server-side session store.
- We drop sticky sessions and let the load balancer spread requests round-robin.
- We turn on CPU-based autoscaling from 3 to 12 instances.

## Consequences

- Any instance can serve any request, so scaling and failover are immediate.
- No session database to run.
- Supersedes ADR 0001.
