#!/usr/bin/env bash
set -euo pipefail

pin="$RUNNER_TEMP/release/production-release.json"
pin_path=web/deployment/production-release.json
[[ "$STAGING_ORIGIN" == "https://utsc-career-navigator-staging.3601167166.workers.dev" ]]
gh auth setup-git
gh repo clone "$WEBSITE" "$RUNNER_TEMP/website"
cd "$RUNNER_TEMP/website"
git config user.name "UTSC data release"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"

open_pr() {
  local target=$1
  local base="release/$target"
  local branch="automation/data-$target-$VERSION"
  local previous
  previous=$(gh pr list --repo "$WEBSITE" --state all --head "$branch" --base "$base" --json number,state,headRefOid --jq '.[0]')
  if [[ -n "$previous" ]]; then
    [[ $(jq -r .state <<< "$previous") != CLOSED ]]
    local previous_head
    previous_head=$(jq -er '.headRefOid' <<< "$previous")
    gh api "repos/$WEBSITE/contents/$pin_path?ref=$previous_head" --jq .content | base64 --decode | cmp "$pin" -
    jq -r .number <<< "$previous"
    return
  fi
  if git show-ref --verify --quiet "refs/remotes/origin/$branch"; then
    git show "origin/$branch:$pin_path" | cmp "$pin" -
  else
    git switch --create "$branch" "origin/$base" >&2
    cp "$pin" "$pin_path"
    git add -- "$pin_path"
    git commit -m "Update $target dataset to $VERSION" >&2
    git push origin "HEAD:refs/heads/$branch" >&2
  fi
  gh pr create --repo "$WEBSITE" --base "$base" --head "$branch" \
    --title "Update $target dataset to $VERSION" \
    --body "Promote the approved data archive for $VERSION. The pin records the ZIP and inventory digests."
}

staging_pr=$(open_pr staging)
if [[ $(gh pr view "$staging_pr" --repo "$WEBSITE" --json state --jq .state) != MERGED ]]; then
  gh pr merge "$staging_pr" --repo "$WEBSITE" --auto --merge
fi

for ((attempt=0; attempt<90; attempt++)); do
  commit=$(gh pr view "$staging_pr" --repo "$WEBSITE" --json mergeCommit --jq '.mergeCommit.oid // empty')
  if [[ -n "$commit" ]] &&
    curl --silent --show-error --fail --max-time 10 "$STAGING_ORIGIN/deployment.json" |
    jq -e --arg commit "$commit" --slurpfile pin "$pin" '
      .target == "staging" and .codeCommit == $commit and
      .datasetVersion == $pin[0].datasetVersion and
      .contractCommit == $pin[0].contractCommit and
      .bundleSha256 == $pin[0].bundleSha256 and
      .inventorySha256 == $pin[0].inventorySha256
    ' >/dev/null; then
    gh api "repos/$WEBSITE/contents/$pin_path?ref=release/production" --jq .content | base64 --decode | cmp "$RUNNER_TEMP/current-pin.json" -
    git fetch origin release/production
    open_pr production
    exit 0
  fi
  sleep 10
done
echo "::error::Staging did not serve the approved release before the deadline."
exit 1
