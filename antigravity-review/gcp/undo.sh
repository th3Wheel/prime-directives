#!/usr/bin/env bash
# Removes what setup.sh created, and only that, in reverse order. Run it in Google Cloud Shell:
#
#   bash undo.sh --project <project-id> [--dry-run]
#
# It reads the state file setup.sh wrote ($HOME/.antigravity-review-gcp-<project>.state). Anything
# setup.sh found already there (an API that was on, an existing pool) is not in the file and is
# left alone. Deleted pools, providers and roles stay recoverable for about 30 days (pools and
# providers) or 7 days (roles) with gcloud's undelete commands.

set -euo pipefail

PROJECT=""
DRY_RUN=0
STATE_DIR="${ANTIGRAVITY_STATE_DIR:-$HOME}"

usage() {
  sed -n '2,4p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --project) PROJECT="${2:-}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage ;;
    *) echo "Unknown argument: $1" >&2; usage ;;
  esac
done

if ! [[ "$PROJECT" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]]; then
  echo "error: --project must be a Google Cloud project ID" >&2
  exit 2
fi
command -v gcloud > /dev/null || { echo "error: gcloud not found; run this in Cloud Shell" >&2; exit 2; }

STATE_FILE="$STATE_DIR/.antigravity-review-gcp-$PROJECT.state"
[ -f "$STATE_FILE" ] || { echo "error: no state file at $STATE_FILE; nothing to undo" >&2; exit 1; }

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'would run: gcloud'; printf ' %q' "$@"; printf '\n'
  else
    gcloud "$@" < /dev/null
  fi
}

entries() { awk -v kind="$1" '$1 == kind' "$STATE_FILE"; }

# Drops one done entry, so a run that stops halfway can simply be run again.
forget() {
  [ "$DRY_RUN" -eq 1 ] && return 0
  grep -vxF "$1" "$STATE_FILE" > "$STATE_FILE.tmp" || true
  mv "$STATE_FILE.tmp" "$STATE_FILE"
}

echo "Project: $PROJECT (state file $STATE_FILE)"

while read -r _ sa member; do
  echo "Removing the workload identity binding on $sa"
  run iam service-accounts remove-iam-policy-binding "$sa" --project "$PROJECT" \
    --role roles/iam.workloadIdentityUser --member "$member" > /dev/null
  forget "wif-binding $sa $member"
done < <(entries wif-binding)

while read -r _ pool provider; do
  echo "Deleting provider $provider"
  run iam workload-identity-pools providers delete "$provider" --project "$PROJECT" \
    --location global --workload-identity-pool "$pool" --quiet
  forget "provider $pool $provider"
done < <(entries provider)

while read -r _ pool; do
  echo "Deleting pool $pool"
  run iam workload-identity-pools delete "$pool" --project "$PROJECT" --location global --quiet
  forget "pool $pool"
done < <(entries pool)

while read -r _ sa role; do
  echo "Removing $role from $sa"
  run projects remove-iam-policy-binding "$PROJECT" --member "serviceAccount:$sa" \
    --role "$role" --condition None --quiet > /dev/null
  forget "project-binding $sa $role"
done < <(entries project-binding)

while read -r _ sa; do
  echo "Deleting service account $sa"
  run iam service-accounts delete "$sa" --project "$PROJECT" --quiet
  forget "sa $sa"
done < <(entries sa)

while read -r _ role; do
  echo "Deleting role $role"
  run iam roles delete "$role" --project "$PROJECT" --quiet
  forget "role $role"
done < <(entries role)

while read -r _ api; do
  echo "Turning off $api (setup.sh turned it on)"
  if run services disable "$api" --project "$PROJECT"; then
    forget "api $api"
  else
    echo "  could not turn off $api (another service may need it); it stays on and in the state file"
  fi
done < <(entries api)

if [ "$DRY_RUN" -eq 1 ]; then
  echo "Dry run: nothing was changed and the state file is kept."
elif [ -s "$STATE_FILE" ]; then
  echo "Done, except the entries still in $STATE_FILE (see above)."
else
  rm -f "$STATE_FILE"
  echo "Done. Delete the four ANTIGRAVITY_* repository variables too; the review then skips itself."
fi
