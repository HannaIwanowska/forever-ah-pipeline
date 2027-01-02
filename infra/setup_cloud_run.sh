#!/usr/bin/env bash
# One-time setup for running snapshot collection as a Cloud Run job: APIs,
# the Artifact Registry repository and its cleanup policy, two service
# accounts and their permissions. The job and its schedule are deployed by
# deploy_cloud_run_job.sh, after the image has been pushed.
#
# Usage: bash setup_cloud_run.sh <PROJECT_ID>
#   PROJECT_ID  Google Cloud project ID
#
# Before running, create the two secrets listed in SECRETS in Secret Manager,
# with the API client ID and client secret as their values. This script checks
# that they exist but never reads their values.
#
# Existing resources are skipped, not updated, so the script can be re-run
# after a partial failure. The cleanup policy and the IAM bindings are applied
# on every run; applying them again changes nothing.

set -euo pipefail

if [[ $# -ne 1 ]]; then
    echo "Usage: bash setup_cloud_run.sh <PROJECT_ID>" >&2
    exit 1
fi

PROJECT_ID="$1"

REGION="us-central1"
BUCKET="gs://forever-ah-pipeline-raw-hi"
REPOSITORY="forever-ah-pipeline"
IMAGE_NAME="pipeline"
JOB_SA_ID="snapshot-collector-job"
SCHEDULER_SA_ID="snapshot-scheduler"
# Must match the --set-secrets names in deploy_cloud_run_job.sh.
SECRETS=("forever-ah-client-id" "forever-ah-client-secret")

JOB_SA_EMAIL="${JOB_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
# The policy file sits next to this script, whatever the current directory.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLEANUP_POLICY_FILE="${SCRIPT_DIR}/artifact_cleanup_policy.json"

# The "describe" checks below hide their output, so a gcloud prompt there would
# look like a hang. With prompts disabled, gcloud uses the default answer.
export CLOUDSDK_CORE_DISABLE_PROMPTS=1

create_service_account_if_missing() {
    local account_id="$1"
    local display_name="$2"
    local email="${account_id}@${PROJECT_ID}.iam.gserviceaccount.com"
    if gcloud iam service-accounts describe "$email" \
        --project="$PROJECT_ID" >/dev/null 2>&1; then
        echo "$account_id already exists, skipping"
    else
        gcloud iam service-accounts create "$account_id" \
            --project="$PROJECT_ID" \
            --display-name="$display_name"
    fi
}

echo "1/7 Enabling APIs"
# The Container Scanning API is not enabled on purpose: it is billed per image.
gcloud services enable \
    run.googleapis.com \
    cloudscheduler.googleapis.com \
    artifactregistry.googleapis.com \
    secretmanager.googleapis.com \
    --project="$PROJECT_ID"

echo "2/7 Checking the secrets (metadata only, never the values)"
# Cloud Run checks access to the secrets when the job is deployed, so they must
# exist first. "describe" and "versions list" return metadata such as names
# and states; only "versions access" returns a value, and it is never called.
for SECRET in "${SECRETS[@]}"; do
    if ! gcloud secrets describe "$SECRET" \
        --project="$PROJECT_ID" >/dev/null 2>&1; then
        echo "Secret $SECRET not found. Create it in Secret Manager first." >&2
        exit 1
    fi
    ENABLED_VERSION="$(gcloud secrets versions list "$SECRET" \
        --project="$PROJECT_ID" \
        --filter="state=ENABLED" \
        --limit=1 \
        --format="value(name)")"
    if [[ -z "$ENABLED_VERSION" ]]; then
        echo "Secret $SECRET has no enabled version. Add its value in Secret Manager first." >&2
        exit 1
    fi
    echo "$SECRET has an enabled version"
done

echo "3/7 Artifact Registry repository: $REPOSITORY"
if gcloud artifacts repositories describe "$REPOSITORY" \
    --project="$PROJECT_ID" \
    --location="$REGION" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    gcloud artifacts repositories create "$REPOSITORY" \
        --project="$PROJECT_ID" \
        --location="$REGION" \
        --repository-format=docker \
        --description="Pipeline images" \
        --disable-vulnerability-scanning
fi

echo "4/7 Cleanup policy: keep only the 2 most recent image versions"
# A version that matches both the delete and the keep rule is kept, so every
# version except the 2 most recent is deleted. The policy runs about once a day.
# The path is a separate argument so that Git Bash converts it for gcloud.
gcloud artifacts repositories set-cleanup-policies "$REPOSITORY" \
    --project="$PROJECT_ID" \
    --location="$REGION" \
    --policy "$CLEANUP_POLICY_FILE" \
    --no-dry-run

echo "5/7 Service accounts: $JOB_SA_ID (runs the job), $SCHEDULER_SA_ID (starts it)"
create_service_account_if_missing "$JOB_SA_ID" "Snapshot collector (Cloud Run job)"
create_service_account_if_missing "$SCHEDULER_SA_ID" "Snapshot collection scheduler"

echo "6/7 Granting $JOB_SA_ID access to the bucket only"
# objectUser, not objectCreator: the state file is read and overwritten on
# every run, and overwriting requires storage.objects.delete.
# --condition=None: required, because deploy_aggregation_job.sh adds a
# conditional binding to the bucket policy.
gcloud storage buckets add-iam-policy-binding "$BUCKET" \
    --member="serviceAccount:${JOB_SA_EMAIL}" \
    --role="roles/storage.objectUser" \
    --condition=None

echo "7/7 Granting $JOB_SA_ID access to the two secrets only"
# Granted on each secret, not on the project, so other secrets stay out of reach.
for SECRET in "${SECRETS[@]}"; do
    gcloud secrets add-iam-policy-binding "$SECRET" \
        --project="$PROJECT_ID" \
        --member="serviceAccount:${JOB_SA_EMAIL}" \
        --role="roles/secretmanager.secretAccessor"
done

# $SCHEDULER_SA_ID gets its only permission (run.invoker on the job) in
# deploy_cloud_run_job.sh, because the job does not exist yet.

echo
echo "Done. Next steps:"
echo "1. Allow Docker to push to the registry (once): gcloud auth configure-docker ${REGION}-docker.pkg.dev"
echo "2. Build, test and push the image as:"
echo "   ${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPOSITORY}/${IMAGE_NAME}:<TAG>"
echo "3. Deploy it: bash deploy_cloud_run_job.sh ${PROJECT_ID} <TAG>"
echo "4. After setup_bigquery.sh, deploy the aggregation job: bash deploy_aggregation_job.sh ${PROJECT_ID} <TAG>"
