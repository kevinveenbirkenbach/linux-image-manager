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
foreign=$(gh api --paginate "repos/$GH_REPO/pulls/$pr/commits" \
    --jq '.[] | select([.author.login, .committer.login, .commit.verification.verified]
               | (.[0] == "dependabot[bot]" or .[0] == "github-actions[bot]")
                 and (.[1] == .[0] or .[1] == "web-flow") and .[2] | not) | .sha')
if [ -n "$foreign" ]; then
    echo "Pull request #$pr carries commits not authored, committed and signed by a bot; leaving it to a reviewed merge:"
    echo "$foreign"
    exit 0
fi
gh pr merge "$pr" --squash --delete-branch --match-head-commit "$HEAD_SHA"
gh workflow run test.yml --ref "$DEFAULT_BRANCH"
