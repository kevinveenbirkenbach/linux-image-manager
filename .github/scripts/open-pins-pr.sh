#!/usr/bin/env bash
set -euo pipefail

branch="${1:?pass the bot branch that carries lim/pins.yml}"
title="chore(pins): refresh upstream image and script pins"

if git diff --quiet -- lim/pins.yml; then
  echo "Pins are current."
  exit 0
fi

git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
gh auth setup-git
git switch -C "$branch"
git commit -m "$title" -- lim/pins.yml
git push --force origin "$branch"

open="$(gh pr list --head "$branch" --state open --json number --jq length)"
if [ "$open" = "0" ]; then
  base="$(gh repo view --json defaultBranchRef --jq .defaultBranchRef.name)"
  gh pr create --base "$base" --head "$branch" --title "$title" \
    --body "Weekly refresh of lim/pins.yml by .github/scripts/refresh_pins.py. Merged automatically once the tests workflow passes."
fi

gh workflow run test.yml --ref "$branch"
