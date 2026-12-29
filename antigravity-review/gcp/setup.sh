#!/usr/bin/env bash
# One-time Google Cloud setup for the Antigravity PR review. Run it in Google Cloud Shell, which
# already has gcloud and is signed in as you:
#
#   bash setup.sh --project <project-id> [--location global] [--dry-run]
#
# It creates, and records in a state file so undo.sh removes exactly that:
#   - the Vertex AI, IAM, IAM Credentials and STS APIs, if they were off
#   - a custom role with only aiplatform.endpoints.predict (call a Vertex AI model, nothing else)
#   - a service account holding only that role
#   - a workload identity pool and a GitHub OIDC provider whose condition accepts only tokens from
#     repositories owned by th3Wheel (numeric owner id) AND only from the reusable workflow
#     th3Wheel/prime-directives/.github/workflows/antigravity-review.yml on main
#   - the binding that lets that provider's identities act as the service account
# No key is created or stored anywhere. At the end it prints the repository variables to set.

set -euo pipefail

PROJECT=""
LOCATION="global"
DRY_RUN=0
GITHUB_OWNER_ID="2407198"
WORKFLOW_PATH="prime-directives/.github/workflows/antigravity-review.yml@refs/heads/main"
POOL="github-actions"
PROVIDER="antigravity-review"
SA_NAME="antigravity-review"
ROLE_ID="antigravityReviewer"
STATE_DIR="${ANTIGRAVITY_STATE_DIR:-$HOME}"

usage() {
  sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'
  exit 2
}

while [ $# -gt 0 ]; do
  case "$1" in
    --project) PROJECT="${2:-}"; shift 2 ;;
    --location) LOCATION="${2:-}"; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    -h|--help) usage ;;
    *) echo "Unknown argument: $1" >&2; usage ;;
  esac
done

if ! [[ "$PROJECT" =~ ^[a-z][a-z0-9-]{4,28}[a-z0-9]$ ]]; then
  echo "error: --project must be a Google Cloud project ID (6-30 lowercase letters, digits, hyphens)" >&2
  exit 2
fi
if ! [[ "$LOCATION" =~ ^[a-z0-9-]+$ ]]; then
  echo "error: --location must look like global or us-central1" >&2
  exit 2
fi
command -v gcloud > /dev/null || { echo "error: gcloud not found; run this in Cloud Shell" >&2; exit 2; }

STATE_FILE="$STATE_DIR/.antigravity-review-gcp-$PROJECT.state"
SA_EMAIL="$SA_NAME@$PROJECT.iam.gserviceaccount.com"
ROLE="projects/$PROJECT/roles/$ROLE_ID"
CONDITION="assertion.repository_owner_id == '$GITHUB_OWNER_ID' && assertion.job_workflow_ref in ['th3Wheel/$WORKFLOW_PATH', 'th3wheel/$WORKFLOW_PATH']"
MAPPING="google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.repository_owner_id=assertion.repository_owner_id,attribute.job_workflow_ref=assertion.job_workflow_ref"

run() {
  if [ "$DRY_RUN" -eq 1 ]; then
    printf 'would run: gcloud'; printf ' %q' "$@"; printf '\n'
  else
    gcloud "$@"
  fi
}

record() {
  [ "$DRY_RUN" -eq 1 ] && return 0
  grep -qxF "$1" "$STATE_FILE" 2> /dev/null || printf '%s\n' "$1" >> "$STATE_FILE"
}

exists() { gcloud "$@" > /dev/null 2>&1; }

echo "Project: $PROJECT"
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
[[ "$PROJECT_NUMBER" =~ ^[0-9]+$ ]] || { echo "error: could not read the project number" >&2; exit 1; }
[ "$DRY_RUN" -eq 1 ] || { touch "$STATE_FILE"; chmod 600 "$STATE_FILE"; }

echo "1/6 APIs"
enabled=$(gcloud services list --enabled --project "$PROJECT" --format='value(config.name)')
for api in aiplatform.googleapis.com iam.googleapis.com iamcredentials.googleapis.com sts.googleapis.com; do
  if grep -qxF "$api" <<< "$enabled"; then
    echo "  $api already on (left alone by undo)"
  else
    run services enable "$api" --project "$PROJECT"
    record "api $api"
  fi
done

echo "2/6 Custom role $ROLE_ID (aiplatform.endpoints.predict only)"
if exists iam roles describe "$ROLE_ID" --project "$PROJECT"; then
  echo "  already exists (left alone by undo)"
else
  run iam roles create "$ROLE_ID" --project "$PROJECT" --title "Antigravity PR reviewer" \
    --description "Call Vertex AI models for the Antigravity PR review, nothing else" \
    --permissions aiplatform.endpoints.predict --stage GA
  record "role $ROLE_ID"
fi

echo "3/6 Service account $SA_EMAIL"
if exists iam service-accounts describe "$SA_EMAIL" --project "$PROJECT"; then
  echo "  already exists (left alone by undo)"
else
  run iam service-accounts create "$SA_NAME" --project "$PROJECT" \
    --display-name "Antigravity PR review (GitHub Actions, keyless)"
  record "sa $SA_EMAIL"
fi
run projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$SA_EMAIL" \
  --role "$ROLE" --condition None --quiet > /dev/null
record "project-binding $SA_EMAIL $ROLE"

echo "4/6 Workload identity pool $POOL"
if exists iam workload-identity-pools describe "$POOL" --project "$PROJECT" --location global; then
  echo "  already exists (left alone by undo)"
else
  run iam workload-identity-pools create "$POOL" --project "$PROJECT" --location global \
    --display-name "GitHub Actions"
  record "pool $POOL"
fi

echo "5/6 GitHub provider $PROVIDER"
if exists iam workload-identity-pools providers describe "$PROVIDER" --project "$PROJECT" \
    --location global --workload-identity-pool "$POOL"; then
  echo "  already exists: updating its condition and mapping"
  run iam workload-identity-pools providers update-oidc "$PROVIDER" --project "$PROJECT" \
    --location global --workload-identity-pool "$POOL" \
    --attribute-mapping "$MAPPING" --attribute-condition "$CONDITION"
else
  run iam workload-identity-pools providers create-oidc "$PROVIDER" --project "$PROJECT" \
    --location global --workload-identity-pool "$POOL" \
    --display-name "Antigravity review workflow" \
    --issuer-uri "https://token.actions.githubusercontent.com" \
    --attribute-mapping "$MAPPING" --attribute-condition "$CONDITION"
  record "provider $POOL $PROVIDER"
fi

echo "6/6 Let the provider's identities act as the service account"
MEMBER="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/$POOL/attribute.repository_owner_id/$GITHUB_OWNER_ID"
run iam service-accounts add-iam-policy-binding "$SA_EMAIL" --project "$PROJECT" \
  --role roles/iam.workloadIdentityUser --member "$MEMBER" > /dev/null
record "wif-binding $SA_EMAIL $MEMBER"

PROVIDER_NAME="projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/$POOL/providers/$PROVIDER"
cat << EOF

Done.$([ "$DRY_RUN" -eq 1 ] && printf ' (dry run: nothing was changed)')
State file for undo.sh: $STATE_FILE

Set these four repository variables (Settings > Secrets and variables > Actions > Variables)
in each repository that calls the review. They are identifiers, not secrets:

  ANTIGRAVITY_GCP_PROJECT      $PROJECT
  ANTIGRAVITY_GCP_LOCATION     $LOCATION
  ANTIGRAVITY_WIF_PROVIDER     $PROVIDER_NAME
  ANTIGRAVITY_SERVICE_ACCOUNT  $SA_EMAIL

Or with the GitHub CLI, once per repository (replace OWNER/REPO):

  gh variable set ANTIGRAVITY_GCP_PROJECT --repo OWNER/REPO --body '$PROJECT'
  gh variable set ANTIGRAVITY_GCP_LOCATION --repo OWNER/REPO --body '$LOCATION'
  gh variable set ANTIGRAVITY_WIF_PROVIDER --repo OWNER/REPO --body '$PROVIDER_NAME'
  gh variable set ANTIGRAVITY_SERVICE_ACCOUNT --repo OWNER/REPO --body '$SA_EMAIL'
EOF
