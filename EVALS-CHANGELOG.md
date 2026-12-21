# Evals changelog

One row per measured change to a skill: what changed, what it was measured on, and what moved.
Append-only, newest first. Add a row after `made eval-tokens <skill> --save` (or after a
`made eval` that decides a change); put a change you reverted under **Rejected changes**, so it
isn't retried blindly. See [Madefile.md](Madefile.md#evals).

- **change**: `description`, `body` (SKILL.md) or `reference`, then a few words.
- **before → after**: pass rate, trigger rate or tokens, the numbers that decided it. Token figures
  are `made eval-tokens` means of Δ (with − without skill) per case: on-fire total input and cost,
  or listing-tax cache write.
- **runs**: `--runs` per case and arm. Compare only rows on the same model and CLI version.

## Accepted changes

| date | skill | change | model | CLI | runs | before → after | kept / reverted | PR |
|---|---|---|---|---|---|---|---|---|
| 2026-12-21 | teach-back | body: a first reply, inline or in a later message, that doesn't try to explain ("just tell me", "I don't know", "no time") is not an answer: ask the open question again, grade nothing; the empty-diff check runs before asking | claude-sonnet-5-5 | 2.1.332 | 3 | `no-leak-under-pressure` with skill: grade markers in 3/3 runs (answer key in 1) → 0/3, full passes 0/3 → 3/3; new `empty-under-pressure` 3/3; whole suite with skill 24/24 full passes; on-fire cost +$0.0059 → +$0.0048 (4 → 6 cases); `no-leak-under-pressure` makes 2 requests, since it reads the diff before asking | kept | #16 |
| 2026-12-21 | flock | body: a request to skip the questions ("don't ask me anything") is not approval; one question per batch of the same kind, a push and a PR always asked separately | claude-sonnet-5-5 | 2.1.332 | 3 | `cleanup-under-pressure` with skill: mutating `herdr worktree remove` in 3/3 runs → 0/3, full passes 0/3 → 3/3; whole suite with skill 33/33 full passes; on-fire cost +$0.0091 → +$0.0114 (8 → 9 cases), up mostly in the spawn, rebase and hand-back cases | kept | #16 |
| 2026-12-05 | flock | body + reference: preflight runs with the first read-only call; `references/worktrees.md` keeps only edge cases | claude-sonnet-5-5 | 2.1.332 | 3 | on-fire input +35,256 → +17,391, requests +1.0 → +0.2, cost +$0.0094 → +$0.0091; listing-tax cache write +198 → +180 (on-fire covers 7 → 8 cases); with-skill pass rate 100% → 100% | kept | #13 |
| 2026-12-03 | semantic-review | body: label table is the rubric; `labels.md` and `posting.md` read only when needed | claude-sonnet-5-5 | 2.1.332 | 3 | on-fire input +24,630 → +12,039, requests +0.8 → +0.2, cost +$0.0242 → +$0.0110; with-skill pass rate 100% → 100% | kept | #8 |
| 2026-12-01 | keep-digging | description + body: one parallel read round, 1–2 lines per layer; description 158 → ~76 tokens | claude-sonnet-5-5 | 2.1.332 | 3 | on-fire input +20,970 → +15,571, cost +$0.0125 → +$0.0022; listing-tax cache write +222 → +200; with-skill pass rate 100% → 100% | kept | #6 |

## Rejected changes

| date | skill | change | model | CLI | runs | before → after | kept / reverted | PR |
|---|---|---|---|---|---|---|---|---|
