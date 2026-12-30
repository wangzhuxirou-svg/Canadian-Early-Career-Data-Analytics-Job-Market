#!/usr/bin/env bash
set -euo pipefail

# Delete private review packs (candidates/) and uploaded review CSVs (review-inbox/)
# older than 14 days. Release candidates waiting for approval are stored elsewhere
# (review-ready/) and are never touched here.
# Usage: prune-review-packs.sh preview|apply
#        prune-review-packs.sh remove POST...
#   preview  count the old files
#   apply    delete the old files, keeping the newest pack
#   remove   delete every pack, because each repeats the text of removed posts,
#            and every uploaded CSV that names one of these post links or IDs
mode=${1:-preview}
[[ "$mode" == preview || "$mode" == apply || "$mode" == remove ]]
shift || true
cutoff=$(date -u -d '14 days ago' +%Y-%m-%dT%H:%M:%S)

list() {
  local found
  found=$(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix "$1" --output json)
  jq -r --arg pattern "$2" --arg cutoff "$cutoff" --argjson all "$3" --argjson keep "$4" '
    [(.Contents // [])[] | select(.Key | test($pattern))] | sort_by(.LastModified)
    | .[:length - $keep] | map(select($all or .LastModified[:19] < $cutoff)) | .[].Key' <<< "${found:-null}"
}

if [[ "$mode" == remove ]]; then
  packs=$(list candidates/ '^candidates/[0-9]+-[0-9]+\.tar\.gz$' true 0)
  csvs=''
  names=()
  for post in "$@"; do
    post=${post%%\?*}
    post=${post%/}
    names+=(-e "${post##*/}")
  done
  while IFS= read -r key; do
    [[ -n "$key" ]] || continue
    aws s3 cp "s3://$BUCKET/$key" "$RUNNER_TEMP/inbox.csv" --only-show-errors
    if grep -qF "${names[@]}" "$RUNNER_TEMP/inbox.csv"; then csvs+="$key"$'\n'; fi
    rm -f "$RUNNER_TEMP/inbox.csv"
  done <<< "$(list review-inbox/ '^review-inbox/[a-f0-9]{64}\.csv$' true 0)"
else
  packs=$(list candidates/ '^candidates/[0-9]+-[0-9]+\.tar\.gz$' false 1)
  csvs=$(list review-inbox/ '^review-inbox/[a-f0-9]{64}\.csv$' false 0)
fi

prune() {
  local key count=0
  while IFS= read -r key; do
    [[ -n "$key" ]] || continue
    if [[ "$mode" != preview ]]; then
      aws s3api delete-object --bucket "$BUCKET" --key "$key" >/dev/null
    fi
    count=$((count + 1))
  done <<< "$1"
  echo "$count"
}

if [[ "$mode" == preview ]]; then verb='Would delete'; else verb='Deleted'; fi
pack_count=$(prune "$packs")
csv_count=$(prune "$csvs")
printf '\n- %s %s review packs and %s uploaded review CSVs\n' "$verb" "$pack_count" "$csv_count" >> "$GITHUB_STEP_SUMMARY"
