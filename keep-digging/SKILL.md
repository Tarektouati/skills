---
name: keep-digging
description: Explain how unfamiliar code or systems work by asking "why" layer by layer down to the root constraint. Use when the user asks how/why something works, is onboarding onto unfamiliar code, or says "keep digging", "five whys", or "don't stop at the surface". Not for incident postmortems or trivial facts.
---

# Keep Digging

Pull a surface fact down, one "why" at a time, to the constraint that produces it.

1. **Read once, in parallel.** Find the relevant code, docs, and config, then read all of
   them in a single round (several tool calls in one turn) before answering. Include docs
   and specs, not only source. Read again only if a layer needs a source you haven't seen.
2. **Go down layers:** what it does → why it's built that way → the constraint or decision
   that forced it → bedrock (an external contract, hard limit, or documented tradeoff).
   Stop at bedrock, usually 3–5 layers, not a fixed 5.
3. **Cite each layer** (`file:line` or doc). If the sources don't say why, write that, and
   mark any guess as an assumption. A short, true chain beats a long, invented one.
4. **Trivial fact?** Answer it directly, with no chain.

## Output

```
1. [surface fact] (source)
   why? →
2. [mechanism] (source)
   why? →
3. [constraint / decision] (source)
   why? →
4. [bedrock] (source)

Root: [one plain-language line]
Note: [optional, one line: a real defect found on the way]
```

Keep each layer to 1–2 lines. No preamble, no recap, no review section. If you spotted a
real defect on the way (a bug, not a style nit), add one `Note:` line after Root.

This is for understanding how something works, not postmortem Five Whys ("what broke").
