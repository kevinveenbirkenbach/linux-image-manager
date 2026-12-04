#!/bin/bash
set -euo pipefail
pr=$(gh pr list --head "$HEAD_BRANCH" --base "$DEFAULT_BRANCH" --state open \
    --json number,author,isCrossRepository,headRefOid \
    --jq '.[] | select(.isCrossRepository == false)
               | select(.author.login == "app/dependabot" or .author.login == "app/github-actions")
               | select(.headRefOid == env.HEAD_SHA) | .number')
if [ -z "$pr" ]; then
    echo "No open bot pull request at $HEAD_SHA on $HEAD_BRANCH."
    exit 0
fi
gh pr merge "$pr" --squash --delete-branch --match-head-commit "$HEAD_SHA"
gh workflow run test.yml --ref "$DEFAULT_BRANCH"
