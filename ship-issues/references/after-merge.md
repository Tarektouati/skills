# After the merge

## Clean up

1. **Check, read only.** `git fetch --prune`, then per PR: is it merged, and is the merged head the commit you pushed last? Is the merged code identical to the stack (`git diff --stat <top branch> origin/<default>` is empty)? If other work was merged too, compare only the batch's files. Is each worktree clean, its agent not working, its issue closed? How is CI on the default branch?
2. **Ask once**, with a multi-select if there are several worktrees. Show the commands and what is lost (ignored build folders, unpushed commits, the agents' sessions):
   - `git pull --ff-only origin <default>`
   - `gh stack unstack --local`, from a worktree of the stack (keeps the stack on GitHub)
   - per worktree: `herdr worktree remove --workspace <id>`, then `git branch -D <branch>`
3. **Run** what was approved, in that order, and stop at the first error. Then show the worktrees, branches and agents that are left.

Say why it is `-D`: a rebase or squash merge gives the commits new hashes, so `-d` refuses. That is only safe after the check in 1. A worktree with uncommitted work, or a PR that isn't merged, is not part of the cleanup.

## Follow-up issues

Collect problems outside the batch's issues in the state file as they come up: from plans, findings marked "separate issue", CI failures, and your own checks.

1. Try to reproduce each one, on the latest release too, with bounded runs. Is it old, or did this batch cause it? A regression that isn't released yet is best fixed before the next release: say so.
2. Search open and closed issues for duplicates.
3. Show every draft in full: title, label and body. Start with a one-line TL;DR, then how to reproduce it, expected and actual, the cause, a suggested fix and a test. Mark what is confirmed, likely or only seen once, and by whom.
4. **Ask, then post** exactly the approved text with `gh issue create --body-file`. Read it back and give the links.

Offer to start a new batch with them. It needs its own upfront approval.
