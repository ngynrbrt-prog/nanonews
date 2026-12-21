#!/usr/bin/env bash
set -euo pipefail

# These passes share an isolated Actions checkout and one longer retry.
dirty=$(git status --porcelain --untracked-files=all -- data/)
if [[ -n "$dirty" ]]; then
  echo '::error::NANONews publisher requires clean data before starting.'
  exit 1
fi
state=$(mktemp -d)
trap 'rm -rf -- "$state"' EXIT
export NANONEWS_ATTEMPT_DIR="$state"
retry_used=0
for pass in 1 2; do
  rm -f -- "$state/cutoff" "$state/snapshot"
  if bash .github/scripts/refresh-batch.sh official 90s; then
    continue
  else
    status=$?
  fi
  if (( status != 124 || retry_used )); then
    echo "::error::NANONews official publication failed (exit $status)."
    exit "$status"
  fi
  if [[ ! -s "$state/cutoff" || ! -s "$state/snapshot" ]]; then
    echo '::error::NANONews timed out before it saved the cutoff and inbox snapshot; refusing to guess.'
    exit 124
  fi
  retry_used=1
  cutoff=$(<"$state/cutoff")
  snapshot=$(<"$state/snapshot")
  echo "::warning::NANONews timed out; checking the original $cutoff issue for one longer retry."
  if NANONEWS_PINNED_CUTOFF="$cutoff" NANONEWS_PINNED_SNAPSHOT="$snapshot" NANONEWS_LONG_RETRY=1 \
      bash .github/scripts/refresh-batch.sh official 240s; then
    :
  else
    status=$?
    echo "::error::NANONews retry failed for $cutoff (exit $status)."
    exit "$status"
  fi
done
