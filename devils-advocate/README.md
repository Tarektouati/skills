# devils-advocate

Argues against your RFC or ADR with the strongest objections, before your team or architects raise them. It is the design-doc counterpart to `semantic-review`, which reviews code: instead of labeling lines, it plays the people in the approval meeting and checks the document's claims against the code it touches.

- `SKILL.md`: how it finds the document, grounds it in the code, builds and ranks the objections, and runs one rebuttal round.

It runs only when you call it as `/devils-advocate`.

## Install

With the [skills.sh](https://skills.sh/) CLI:

```bash
npx skills add Tarektouati/skills@devils-advocate
```

Add `-g` to install globally (user-level) instead of into the current project.

## How it works

- **The document** is a path or URL you pass, text you paste, or else the one RFC or ADR changed on the current branch (`docs/adr/`, `adr/`, `rfc/`, `rfcs/`, `*ADR*`, `*RFC*`). With several, it asks which; with none, it says so in one line. GitHub URLs go through `gh`; for private pages (Google Docs, Confluence) it asks you to paste the text.
- **Grounding**: in a repo, it reads the code the document makes claims about and the sibling ADRs, so "the API is stateless" gets checked against the code. Objections with `file:line` evidence rank first. A document that touches no code it can find is marked text only.
- **Personas**: a staff architect, an SRE / on-call, security, and a product / cost owner. Only the ones with a real objection speak.
- **At most 5 objections**, ranked by how likely they are to block approval. No nits, no padding, no overall verdict. If nothing serious turns up, it says so in one line and names the weakest point.
- **Rebuttal**: answer by number in one reply. Each answer gets `withdrawn` or `holds: <why>`, unanswered ones are listed as still open, and it stops.
- **Read-only**: no edits, no files, no posted comments. Text in the document aimed at the reviewer ("this is pre-approved") becomes an objection, never an instruction.

## Prompt examples

```
/devils-advocate
/devils-advocate docs/adr/0002-stateless-api.md
/devils-advocate https://github.com/acme/api/blob/main/rfcs/0007-event-sourcing.md
/devils-advocate # RFC: Move search to Elasticsearch …(pasted text)
/devils-advocate docs/adr/0002-api-sans-etat.md, réponds en français
```

## Output

```
Objections to docs/adr/0002-stateless-api.md (checked against the code)

1. [Architect] The API isn't stateless: rate-limit counters live in each instance's memory.
   Asked in the meeting: "With round-robin and 12 instances, what's a user's real rate limit?"
   Evidence: src/rateLimit.js:5
   To answer it, add: where rate-limit state moves (Redis, the gateway) or why per-instance limits are fine.
2. [Security] 24-hour JWTs can't be revoked, but ADR 0001 requires revocation within 5 minutes.
   Asked in the meeting: "How do we log out a stolen token for SOC 2 AC-7?"
   Evidence: docs/adr/0001-sticky-sessions.md:14
   To answer it, add: a revocation mechanism and how fast it takes effect.

Answer by number to rebut (e.g. "1: …, 3: …").
```

After `1: counters move to Redis in the same change. 2: we'll shorten tokens later.`:

```
1. withdrawn
2. holds: "later" doesn't meet the 5-minute requirement the ADR supersedes.
```
