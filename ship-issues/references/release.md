# Release

Every step that others can see has its own question. The upfront approval of a batch never covers a release.

## 1. Find out how this repo releases (read only)

Read the release workflow, the changelog tool's config, CONTRIBUTING, and the last two releases with their tags: is the tag annotated, what triggers the release, is there a protected environment, what is generated? What did the commits right after the last release change (version pins, docs)? If there is no release setup, say so and stop.

## 2. Draft

- List the commits and merged PRs since the last tag, and the docs that changed. Try the new features, on the last release and on the default branch.
- Write for users: a TL;DR, what is new with one example each, what is fixed, how to update. Leave out internal work, and **bugs that were never in a release**.
- Suggest a version from the changes: breaking, feature or fix. Say what is open or untested, and whether CI passes on the commit to be tagged.
- Show the full notes, the version, the exact commands, and the moment from which it is public. **Ask.**

## 3. Tag

- Check that the default branch is still at the approved commit and that the tag doesn't exist. Create it like the earlier tags and push only that tag.
- If the job waits for an approval (a protected environment), that click is the user's: give the link and the steps. Never approve it yourself.
- Watch the job in the background. If it fails, change nothing and bring the cause. Never move or delete a pushed tag.

## 4. Notes and check

- Put the approved notes above the generated text, and keep that text. Read the release back and compare.
- Check it as a user would: the files are there, an install into a scratch directory works and reports the new version, signatures and attestations verify, and the package managers have it. Say what you didn't try.

## 5. Version bump

If the last release was followed by commits that bump pins or examples, **ask**, then make the same ones on a branch, run the gate, and open a draft PR. Search for the old version in the docs too. After the merge, clean up as in `references/after-merge.md`.
