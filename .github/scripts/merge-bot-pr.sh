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
range=$(gh api "repos/$GH_REPO/compare/$DEFAULT_BRANCH...$HEAD_SHA")
if [ "$(jq '.commits | length' <<<"$range")" != "$(jq '.total_commits' <<<"$range")" ]; then
    echo "Pull request #$pr has more commits than one compare lists; leaving it to a reviewed merge."
    exit 0
fi
foreign=$(jq -r '.commits[] | select([.author.login, .committer.login, .commit.verification.verified]
               | (.[0] == "dependabot[bot]" or .[0] == "github-actions[bot]")
                 and (.[1] == .[0] or .[1] == "web-flow") and .[2] | not) | .sha' <<<"$range")
if [ -n "$foreign" ]; then
    echo "Pull request #$pr carries commits not authored, committed and signed by a bot; leaving it to a reviewed merge:"
    echo "$foreign"
    exit 0
fi
gh pr merge "$pr" --squash --delete-branch --match-head-commit "$HEAD_SHA"
gh workflow run test.yml --ref "$DEFAULT_BRANCH"
