#!/usr/bin/env bash
# Lets the GitHub Actions workflow write to the raw snapshot bucket through
# Workload Identity Federation, without a service account key.
#
# Usage: bash create_github_wif.sh <PROJECT_ID> <REPOSITORY_ID>
#   PROJECT_ID     Google Cloud project ID
#   REPOSITORY_ID  numeric GitHub repository ID (not the repository name)
#
# Existing resources are skipped, not updated, so the script can be re-run
# after a partial failure.

set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: bash create_github_wif.sh <PROJECT_ID> <REPOSITORY_ID>" >&2
    exit 1
fi

PROJECT_ID="$1"
REPOSITORY_ID="$2"

if [[ ! "$REPOSITORY_ID" =~ ^[0-9]+$ ]]; then
    echo "REPOSITORY_ID must be the numeric repository ID, got: $REPOSITORY_ID" >&2
    exit 1
fi

BUCKET="gs://forever-ah-pipeline-raw-hi"
SERVICE_ACCOUNT_ID="snapshot-collector"
SERVICE_ACCOUNT_EMAIL="${SERVICE_ACCOUNT_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
POOL_ID="github-actions"
PROVIDER_ID="forever-ah-pipeline"
# Workload identity pools exist only in the "global" location.
POOL_LOCATION="global"

# The "describe" checks below hide their output, so a gcloud prompt there would
# look like a hang. With prompts disabled, gcloud uses the default answer.
export CLOUDSDK_CORE_DISABLE_PROMPTS=1

echo "1/6 Enabling APIs"
gcloud services enable \
    iam.googleapis.com \
    cloudresourcemanager.googleapis.com \
    iamcredentials.googleapis.com \
    sts.googleapis.com \
    --project="$PROJECT_ID"

echo "2/6 Service account: $SERVICE_ACCOUNT_ID"
if gcloud iam service-accounts describe "$SERVICE_ACCOUNT_EMAIL" \
    --project="$PROJECT_ID" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    gcloud iam service-accounts create "$SERVICE_ACCOUNT_ID" \
        --project="$PROJECT_ID" \
        --display-name="Snapshot collector (GitHub Actions)"
fi

echo "3/6 Workload identity pool: $POOL_ID"
if gcloud iam workload-identity-pools describe "$POOL_ID" \
    --project="$PROJECT_ID" \
    --location="$POOL_LOCATION" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    gcloud iam workload-identity-pools create "$POOL_ID" \
        --project="$PROJECT_ID" \
        --location="$POOL_LOCATION" \
        --display-name="GitHub Actions"
fi

echo "4/6 OIDC provider: $PROVIDER_ID"
if gcloud iam workload-identity-pools providers describe "$PROVIDER_ID" \
    --project="$PROJECT_ID" \
    --location="$POOL_LOCATION" \
    --workload-identity-pool="$POOL_ID" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    # The issuer is shared by all of GitHub, so the condition is what limits
    # access to this repository. The numeric ID cannot be reused, unlike a name.
    gcloud iam workload-identity-pools providers create-oidc "$PROVIDER_ID" \
        --project="$PROJECT_ID" \
        --location="$POOL_LOCATION" \
        --workload-identity-pool="$POOL_ID" \
        --display-name="forever-ah-pipeline repo" \
        --issuer-uri="https://token.actions.githubusercontent.com" \
        --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id" \
        --attribute-condition="assertion.repository_id == '${REPOSITORY_ID}' && assertion.ref == 'refs/heads/main'"
fi

echo "5/6 Granting the service account access to the bucket only"
# objectUser, not objectCreator: the state file is read and overwritten on
# every run, and overwriting requires storage.objects.delete.
# --condition=None: required, because deploy_aggregation_job.sh adds a
# conditional binding to the bucket policy.
gcloud storage buckets add-iam-policy-binding "$BUCKET" \
    --member="serviceAccount:${SERVICE_ACCOUNT_EMAIL}" \
    --role="roles/storage.objectUser" \
    --condition=None

echo "6/6 Allowing the repository to use the service account"
# Full name, with the project number: projects/<NUMBER>/locations/global/...
POOL_NAME="$(gcloud iam workload-identity-pools describe "$POOL_ID" \
    --project="$PROJECT_ID" \
    --location="$POOL_LOCATION" \
    --format="value(name)")"
gcloud iam service-accounts add-iam-policy-binding "$SERVICE_ACCOUNT_EMAIL" \
    --project="$PROJECT_ID" \
    --role="roles/iam.workloadIdentityUser" \
    --member="principalSet://iam.googleapis.com/${POOL_NAME}/attribute.repository_id/${REPOSITORY_ID}"

echo
echo "Done. Set these GitHub Actions variables (they are not secrets):"
echo "GCP_WORKLOAD_IDENTITY_PROVIDER=${POOL_NAME}/providers/${PROVIDER_ID}"
echo "GCP_SERVICE_ACCOUNT=${SERVICE_ACCOUNT_EMAIL}"
