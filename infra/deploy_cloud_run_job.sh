#!/usr/bin/env bash
# Deploys a pushed image as the Cloud Run job that collects snapshots and makes
# sure its Cloud Scheduler trigger exists. Run it after setup_cloud_run.sh, and
# again after every new image push.
#
# The aggregation job uses the same image: after every push, also run
# deploy_aggregation_job.sh with the same tag. The registry keeps only the 2
# most recent versions, so a job left behind would lose its image.
#
# Usage: bash deploy_cloud_run_job.sh <PROJECT_ID> <IMAGE_TAG>
#   PROJECT_ID  Google Cloud project ID
#   IMAGE_TAG   tag of an image already pushed to Artifact Registry
#               (the git short SHA of the commit it was built from)
#
# The job is created or updated on every run, so its settings always match
# this script. The scheduler job is created only if it is missing, and is
# paused right after creation, so a new schedule starts only after the job
# has been checked. An existing scheduler job is skipped, so its paused or
# enabled state never changes here.

set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: bash deploy_cloud_run_job.sh <PROJECT_ID> <IMAGE_TAG>" >&2
    exit 1
fi

PROJECT_ID="$1"
IMAGE_TAG="$2"

# Docker tag syntax: letters, digits, "_", "." and "-", up to 128 characters.
if [[ ! "$IMAGE_TAG" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]]; then
    echo "IMAGE_TAG is not a valid Docker tag, got: $IMAGE_TAG" >&2
    exit 1
fi

REGION="us-central1"
REPOSITORY="forever-ah-pipeline"
IMAGE_NAME="pipeline"
JOB_NAME="collect-snapshots"
SCHEDULER_JOB_NAME="collect-snapshots-schedule"
# Minutes 15 and 45 of every hour, as in the GitHub Actions workflow.
SCHEDULE="15,45 * * * *"
JOB_SA_EMAIL="snapshot-collector-job@${PROJECT_ID}.iam.gserviceaccount.com"
SCHEDULER_SA_EMAIL="snapshot-scheduler@${PROJECT_ID}.iam.gserviceaccount.com"
# Must match the SECRETS names in setup_cloud_run.sh.
CLIENT_ID_SECRET="forever-ah-client-id"
CLIENT_SECRET_SECRET="forever-ah-client-secret"

IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPOSITORY}/${IMAGE_NAME}:${IMAGE_TAG}"
JOB_RUN_URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${JOB_NAME}:run"

# The "describe" checks below hide their output, so a gcloud prompt there would
# look like a hang. With prompts disabled, gcloud uses the default answer.
export CLOUDSDK_CORE_DISABLE_PROMPTS=1

echo "1/4 Resolving the image digest: $IMAGE"
# Deploying by digest pins the job to this exact image, even if the tag is
# later moved to another image.
if ! IMAGE_DIGEST="$(gcloud artifacts docker images describe "$IMAGE" \
    --format="value(image_summary.fully_qualified_digest)")"; then
    echo "Image $IMAGE not found. Push it first." >&2
    exit 1
fi
if [[ "$IMAGE_DIGEST" != *"@sha256:"* ]]; then
    echo "Could not read a digest for $IMAGE, got: '$IMAGE_DIGEST'" >&2
    exit 1
fi
echo "$IMAGE_DIGEST"

echo "2/4 Deploying the Cloud Run job: $JOB_NAME"
# --service-account: without it the job would run as the default Compute
#   Engine service account, which has the Editor role on the whole project.
# --set-secrets: the job stores only references to the secrets, never the
#   values. "latest" is resolved when each execution starts, so a new secret
#   version needs no redeploy.
# --max-retries, --task-timeout: one retry and 10 minutes per attempt, so
#   even a failed execution (2 x 10 minutes) ends before the next run.
# --memory: the parsed JSON of a snapshot takes several times its raw size.
gcloud run jobs deploy "$JOB_NAME" \
    --project="$PROJECT_ID" \
    --region="$REGION" \
    --image="$IMAGE_DIGEST" \
    --service-account="$JOB_SA_EMAIL" \
    --set-secrets="CLIENT_ID=${CLIENT_ID_SECRET}:latest,CLIENT_SECRET=${CLIENT_SECRET_SECRET}:latest" \
    --tasks=1 \
    --max-retries=1 \
    --task-timeout=10m \
    --cpu=1 \
    --memory=1Gi

echo "3/4 Allowing the scheduler's service account to run this job only"
gcloud run jobs add-iam-policy-binding "$JOB_NAME" \
    --project="$PROJECT_ID" \
    --region="$REGION" \
    --member="serviceAccount:${SCHEDULER_SA_EMAIL}" \
    --role="roles/run.invoker"

echo "4/4 Cloud Scheduler job: $SCHEDULER_JOB_NAME"
if gcloud scheduler jobs describe "$SCHEDULER_JOB_NAME" \
    --project="$PROJECT_ID" \
    --location="$REGION" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    # The scheduler only starts an execution and gets an answer right away;
    # it does not wait for the job to finish. Its retry covers a failed start,
    # the job's --max-retries covers a failed run.
    gcloud scheduler jobs create http "$SCHEDULER_JOB_NAME" \
        --project="$PROJECT_ID" \
        --location="$REGION" \
        --schedule="$SCHEDULE" \
        --time-zone="Etc/UTC" \
        --uri="$JOB_RUN_URI" \
        --http-method=POST \
        --oauth-service-account-email="$SCHEDULER_SA_EMAIL" \
        --max-retry-attempts=1
    # There is no flag to create a paused job, so it is paused right away.
    gcloud scheduler jobs pause "$SCHEDULER_JOB_NAME" \
        --project="$PROJECT_ID" \
        --location="$REGION"
fi

SCHEDULER_STATE="$(gcloud scheduler jobs describe "$SCHEDULER_JOB_NAME" \
    --project="$PROJECT_ID" \
    --location="$REGION" \
    --format="value(state)")"

echo
echo "Done. Deployed image: $IMAGE_DIGEST"
echo "Scheduler state: $SCHEDULER_STATE"
if [[ "$SCHEDULER_STATE" == "PAUSED" ]]; then
    echo "Resume it with: gcloud scheduler jobs resume $SCHEDULER_JOB_NAME --location $REGION"
fi
echo "Run the job once by hand: gcloud run jobs execute $JOB_NAME --region $REGION --wait"
