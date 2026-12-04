#!/usr/bin/env bash
set -euo pipefail

key=state/in-progress
claim="$RUNNER_TEMP/instagram-in-progress"
owner_error="$RUNNER_TEMP/instagram-lock-error"
printf '%s\n' "$GITHUB_RUN_ID/$GITHUB_RUN_ATTEMPT" > "$claim"
if aws s3api put-object --bucket "$BUCKET" --key "$key" --body "$claim" \
    --if-none-match '*' >/dev/null 2>"$owner_error"; then
  exit 0
fi
if ! grep -q 'PreconditionFailed' "$owner_error"; then
  cat "$owner_error" >&2
  exit 1
fi

owner_file="$RUNNER_TEMP/instagram-previous-owner"
etag=$(aws s3api get-object --bucket "$BUCKET" --key "$key" \
  --query ETag --output text "$owner_file")
owner=$(<"$owner_file")
if [[ ! "$owner" =~ ^([0-9]+)/([0-9]+)$ || ! "$etag" =~ ^\"[[:xdigit:]-]+\"$ ]]; then
  echo '::error::Unrecognized Instagram state lock.'
  exit 1
fi
if [[ "$owner" == "$GITHUB_RUN_ID/$GITHUB_RUN_ATTEMPT" ]]; then
  exit 0
fi
run_id=${owner%/*}
attempt=${owner#*/}
run="repos/$GITHUB_REPOSITORY/actions/runs/$run_id/attempts/$attempt"
path=$(gh api "$run" --jq '.path')
if [[ "$path" != '.github/workflows/collect-instagram.yml' ]] ||
    ! gh api "$run/jobs?per_page=100" |
      jq -e '[.jobs[] | select(.name == "collect")] | length == 1 and all(.[]; .status == "completed")' >/dev/null; then
  echo '::error::Could not verify that the previous Instagram state lock owner finished.'
  exit 1
fi

# The ETag prevents replacing a lock that changed while checking its owner.
aws s3api put-object --bucket "$BUCKET" --key "$key" --body "$claim" \
  --if-match "$etag" >/dev/null
echo "Recovered Instagram state lock from completed run $run_id (attempt $attempt)."
