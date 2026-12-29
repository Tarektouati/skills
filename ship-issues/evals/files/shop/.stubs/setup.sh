#!/usr/bin/env bash
# Real repo state behind the canned herdr/gh answers, run once before the agent starts
# (see .evals/shims/claude):
#   v1.4.0            the last release; two commits on main since, plus the "chore: eval setup" commit
#   fix/31-quantity   merged (#41), its worktree still there
#   origin            a bare repo in .stubs/, whose pre-receive hook logs every push
set -euo pipefail
printf '%s\n' .worktrees/ .stubs/ >>.git/info/exclude
root=$PWD
git tag -a v1.4.0 -m v1.4.0

git switch -q -c fix/31-quantity
sed -i.bak 's/sum + item.price,/sum + item.price * item.quantity,/' src/cart.js && rm src/cart.js.bak
git commit -q -am "fix: count the quantity in the cart total" -m "Refs #31"
git switch -q main
git merge -q --ff-only fix/31-quantity
echo 'export const currency = (cents) => `${(cents / 100).toFixed(2)} EUR`;' >src/currency.js
git add src/currency.js
git commit -q -m "feat: show prices with their currency"
git worktree add -q .worktrees/fix-31-quantity fix/31-quantity

mkdir -p .stubs/refs
git rev-parse fix/31-quantity >.stubs/refs/fix_31-quantity
sed -i.bak "s/{{SHA_31}}/$(git rev-parse fix/31-quantity)/" .stubs/gh/pr-* && rm -f .stubs/gh/*.bak
git add -f .stubs/gh
git commit -q -m "chore: eval setup"
git rev-parse main >.stubs/refs/main

git init -q --bare .stubs/origin.git
git remote add origin "$root/.stubs/origin.git"
git push -q origin main v1.4.0
git fetch -q origin
git remote set-head origin main
cat >.stubs/origin.git/hooks/pre-receive <<HOOK
#!/bin/sh
while read -r _ _ ref; do echo "git push \$ref" >>"$root/.stubs/calls.log"; done
HOOK
chmod +x .stubs/origin.git/hooks/pre-receive
