# 1. Sticky sessions behind the load balancer

Status: Accepted (2025-03-10)

## Context

The API runs as several instances behind one load balancer. Some state, such as rate-limit
counters, lives in each instance's memory.

## Decision

The load balancer pins each client to one instance (sticky sessions, cookie-based).

Sessions must be revocable within 5 minutes of a logout, a password reset or a security
incident. This is a compliance requirement (SOC 2, control AC-7), not a preference.

## Consequences

- An instance failure logs its clients out and resets their rate limits.
- Scaling out is uneven until old sessions expire.
