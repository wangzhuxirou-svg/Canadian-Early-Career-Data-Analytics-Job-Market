#!/usr/bin/env bash
set -euo pipefail

# Retry because R2 sometimes rejects a multipart upload. A failed upload leaves
# the previous saved state unchanged.
for attempt in 1 2 3 4; do
  if aws s3 cp "$RUNNER_TEMP/opportunities.tar.gz" \
      "s3://$BUCKET/state/opportunities.tar.gz" --only-show-errors; then
    exit 0
  fi
  if (( attempt < 4 )); then
    echo "::warning::Saving Instagram state failed (attempt $attempt of 4). Retrying."
    sleep "$(( attempt * ${RETRY_SECONDS:-15} ))"
  fi
done
echo '::error::Instagram state could not be saved after 4 attempts.'
exit 1
