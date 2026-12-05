# teach-back

A learning skill that turns `keep-digging` around. Instead of the agent explaining, **you** explain what changed in the session and why, and the skill grades your explanation against the real diff and the reasoning behind it. Use it before you accept agent-written code you only half followed.

- `SKILL.md`: how it scopes the diff, builds a hidden answer key, quizzes you, and grades.

It runs only when you call it as `/teach-back`.

## Install

With the [skills.sh](https://skills.sh/) CLI:

```bash
npx skills add Tarektouati/skills@teach-back
```

Add `-g` to install globally (user-level) instead of into the current project.

## How it works

- **What changed** comes from git: on a feature branch, everything since the merge-base with the default branch plus uncommitted changes; on the default branch, uncommitted changes plus the session's commits.
- **Why** comes from the session. In a fresh session it falls back to code, comments and commit messages, and says so.
- Before asking anything, it builds 3–7 key points (core behavior change, the main decision, a non-obvious edge case or risk). You never see them before the grade.
- It asks one open question with no hints, then at most 3 follow-ups on what you left out.
- The grade separates a confident wrong belief (⚠️) from a point you missed (❌), each with a `file:line` correction, then offers one retry on the 🟡/❌/⚠️ points. A wrong claim about something outside the key still gets a ⚠️ line, but doesn't count in the score.
- If nothing meaningful changed, it says so in one line and stops.

## Prompt examples

```
/teach-back
/teach-back The cache key now includes the filters, so switching filters stops serving stale results…
/teach-back J'ai déplacé le debounce dans search() pour que tous les appels en profitent…
```

## Output

```
✅ Cache key includes the filters, so a filter change no longer hits a stale entry
⚠️ "The debounce was removed"
   Actually: it moved from the input handler into search(), so every caller is debounced (src/search.js:12)
❌ Empty or whitespace queries return [] without a request
   search() returns early before the fetch (src/search.js:8)

1/3 solid. Retry the 🟡/❌/⚠️ points? (yes/no)
```
