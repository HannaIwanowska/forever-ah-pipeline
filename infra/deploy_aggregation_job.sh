#!/usr/bin/env bash
# Deploys a pushed image as the Cloud Run job that loads price aggregates into
# BigQuery, with its permissions and its Cloud Scheduler trigger. Run it after
# setup_cloud_run.sh and setup_bigquery.sh, and again after every new image
# push, together with deploy_cloud_run_job.sh: both jobs use the same image.
#
# Usage: bash deploy_aggregation_job.sh <PROJECT_ID> <IMAGE_TAG>
#   PROJECT_ID  Google Cloud project ID
#   IMAGE_TAG   tag of an image already pushed to Artifact Registry
#               (the git short SHA of the commit it was built from)
#
# The job is created or updated on every run, so its settings always match
# this script. The IAM bindings are applied on every run; applying them again
# changes nothing. The scheduler job is created only if it is missing, and is
# paused right after creation, so a new schedule starts only after the job
# has been checked. An existing scheduler job is skipped, so its paused or
# enabled state never changes here.

set -euo pipefail

if [[ $# -ne 2 ]]; then
    echo "Usage: bash deploy_aggregation_job.sh <PROJECT_ID> <IMAGE_TAG>" >&2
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
BUCKET_NAME="forever-ah-pipeline-raw-hi"
# Must match OMITTED_PATH in src/forever_ah_pipeline/storage.py.
OMITTED_OBJECT="state/omitted.json"
JOB_NAME="aggregate-snapshots"
SCHEDULER_JOB_NAME="aggregate-snapshots-schedule"
# Minutes 25 and 55 of every hour: 10 minutes after each collection run.
SCHEDULE="25,55 * * * *"
# Created by setup_bigquery.sh, with read access to the bucket, write access to
# the BigQuery dataset and the right to run BigQuery jobs.
JOB_SA_ID="snapshot-aggregator-job"
SCHEDULER_SA_ID="aggregator-scheduler"
JOB_SA_EMAIL="${JOB_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"
SCHEDULER_SA_EMAIL="${SCHEDULER_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"

IMAGE="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPOSITORY}/${IMAGE_NAME}:${IMAGE_TAG}"
JOB_RUN_URI="https://run.googleapis.com/v2/projects/${PROJECT_ID}/locations/${REGION}/jobs/${JOB_NAME}:run"

# The "describe" checks below hide their output, so a gcloud prompt there would
# look like a hang. With prompts disabled, gcloud uses the default answer.
export CLOUDSDK_CORE_DISABLE_PROMPTS=1

echo "1/6 Resolving the image digest: $IMAGE"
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

echo "2/6 Service accounts: $JOB_SA_ID (runs the job), $SCHEDULER_SA_ID (starts it)"
if ! gcloud iam service-accounts describe "$JOB_SA_EMAIL" \
    --project="$PROJECT_ID" >/dev/null 2>&1; then
    echo "$JOB_SA_ID not found. Run setup_bigquery.sh first." >&2
    exit 1
fi
if gcloud iam service-accounts describe "$SCHEDULER_SA_EMAIL" \
    --project="$PROJECT_ID" >/dev/null 2>&1; then
    echo "$SCHEDULER_SA_ID already exists, skipping"
else
    gcloud iam service-accounts create "$SCHEDULER_SA_ID" \
        --project="$PROJECT_ID" \
        --display-name="Snapshot aggregation scheduler"
fi

echo "3/6 Granting $JOB_SA_ID write access to $OMITTED_OBJECT only"
# The condition limits the role to one object, so the job can overwrite neither
# raw snapshots nor the collection state. It works only with uniform
# bucket-level access, which create_bucket.sh turns on.
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
    --member="serviceAccount:${JOB_SA_EMAIL}" \
    --role="roles/storage.objectUser" \
    --condition="expression=resource.name == 'projects/_/buckets/${BUCKET_NAME}/objects/${OMITTED_OBJECT}',title=omitted-state-file-only"

echo "4/6 Deploying the Cloud Run job: $JOB_NAME"
# --command: replaces the default command of the image, which is collection.
#   Dates for a recalculation are added with --args when the job is run by hand.
# --service-account: without it the job would run as the default Compute
#   Engine service account, which has the Editor role on the whole project.
# --max-retries=0: a rejected snapshot ends the run with code 1 and is omitted
#   from then on, so a retry would succeed and hide the problem. After other
#   errors, the next scheduled run loads whatever is still missing.
# --task-timeout: shorter than the 30 minutes between runs, so that scheduled
#   runs never overlap; two runs at once could load the same snapshot twice.
# --memory: the parsed JSON of a snapshot takes several times its raw size.
gcloud run jobs deploy "$JOB_NAME" \
    --project="$PROJECT_ID" \
    --region="$REGION" \
    --image="$IMAGE_DIGEST" \
    --command="python,scripts/run_aggregation.py" \
    --service-account="$JOB_SA_EMAIL" \
    --tasks=1 \
    --max-retries=0 \
    --task-timeout=25m \
    --cpu=1 \
    --memory=1Gi

echo "5/6 Allowing $SCHEDULER_SA_ID to run this job only"
gcloud run jobs add-iam-policy-binding "$JOB_NAME" \
    --project="$PROJECT_ID" \
    --region="$REGION" \
    --member="serviceAccount:${SCHEDULER_SA_EMAIL}" \
    --role="roles/run.invoker"

echo "6/6 Cloud Scheduler job: $SCHEDULER_JOB_NAME"
if gcloud scheduler jobs describe "$SCHEDULER_JOB_NAME" \
    --project="$PROJECT_ID" \
    --location="$REGION" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    # The scheduler only starts an execution and gets an answer right away;
    # it does not wait for the job to finish. Its retry covers a failed start.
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
echo "Load missing snapshots by hand: gcloud run jobs execute $JOB_NAME --region $REGION --wait"
echo "Recalculate days (pause the schedule first):"
echo "gcloud run jobs execute $JOB_NAME --region $REGION --wait --args=\"--start-date=YYYY-MM-DD,--end-date=YYYY-MM-DD\""
