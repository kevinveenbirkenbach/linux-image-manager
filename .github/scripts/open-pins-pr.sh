#!/usr/bin/env bash
set -euo pipefail

branch="${1:?pass the bot branch that carries lim/pins.yml}"
title="chore(pins): refresh upstream image and script pins"

if git diff --quiet -- lim/pins.yml; then
  echo "Pins are current."
  exit 0
fi

repo="repos/$GITHUB_REPOSITORY"
head="$(git rev-parse HEAD)"
gh api -X PATCH "$repo/git/refs/heads/$branch" -f sha="$head" -F force=true \
  || gh api -X POST "$repo/git/refs" -f ref="refs/heads/$branch" -f sha="$head"
gh api -X PUT "$repo/contents/lim/pins.yml" -f branch="$branch" -f message="$title" \
  -f sha="$(git rev-parse HEAD:lim/pins.yml)" -f content="$(base64 -w0 lim/pins.yml)" >/dev/null

open="$(gh pr list --head "$branch" --state open --json number --jq length)"
if [ "$open" = "0" ]; then
  base="$(gh repo view --json defaultBranchRef --jq .defaultBranchRef.name)"
  gh pr create --base "$base" --head "$branch" --title "$title" \
    --body "Weekly refresh of lim/pins.yml by .github/scripts/refresh_pins.py. Merged automatically once the tests workflow passes."
fi

gh workflow run test.yml --ref "$branch"
