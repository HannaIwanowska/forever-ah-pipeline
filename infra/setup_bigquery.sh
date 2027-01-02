#!/usr/bin/env bash
# One-time setup for storing price aggregates in BigQuery: the dataset, the
# table and the service account of the aggregation job, with its permissions.
# The job, its schedule and its write access to the list of omitted snapshots
# are set up by deploy_aggregation_job.sh.
#
# Usage: bash setup_bigquery.sh <PROJECT_ID>
#   PROJECT_ID  Google Cloud project ID
#
# Existing resources are skipped, not updated, so the script can be re-run
# after a partial failure. This also means that a later change of the schema
# file or of the settings below does not reach an existing dataset or table.
# The IAM bindings are applied on every run; applying them again changes nothing.

set -euo pipefail

if [[ $# -ne 1 ]]; then
    echo "Usage: bash setup_bigquery.sh <PROJECT_ID>" >&2
    exit 1
fi

PROJECT_ID="$1"

LOCATION="us-central1"
BUCKET="gs://forever-ah-pipeline-raw-hi"
DATASET="forever_ah"
TABLE="item_prices"
AGGREGATOR_SA_ID="snapshot-aggregator-job"
AGGREGATOR_SA_EMAIL="${AGGREGATOR_SA_ID}@${PROJECT_ID}.iam.gserviceaccount.com"

# API data must not be stored for longer than 30 days. BigQuery takes seconds.
PARTITION_EXPIRATION_SECONDS=$((28 * 24 * 60 * 60))
# Expired data stays readable through time travel. 48 hours is the minimum,
# the default is 7 days.
MAX_TIME_TRAVEL_HOURS=48

# The schema file sits next to this script, whatever the current directory.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCHEMA_FILE="${SCRIPT_DIR}/item_prices_schema.json"

# The "describe" checks below hide their output, so a gcloud prompt there would
# look like a hang. With prompts disabled, gcloud uses the default answer.
# bq asks for a default project only if --project_id is missing.
export CLOUDSDK_CORE_DISABLE_PROMPTS=1

echo "1/7 Enabling APIs"
gcloud services enable \
    bigquery.googleapis.com \
    iam.googleapis.com \
    cloudresourcemanager.googleapis.com \
    --project="$PROJECT_ID"

echo "2/7 Service account: $AGGREGATOR_SA_ID"
if gcloud iam service-accounts describe "$AGGREGATOR_SA_EMAIL" \
    --project="$PROJECT_ID" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    gcloud iam service-accounts create "$AGGREGATOR_SA_ID" \
        --project="$PROJECT_ID" \
        --display-name="Snapshot aggregator (Cloud Run job)"
fi

echo "3/7 Dataset: $DATASET"
if bq --project_id="$PROJECT_ID" show --dataset \
    "${PROJECT_ID}:${DATASET}" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    # The location of a dataset cannot be changed later.
    bq --project_id="$PROJECT_ID" --location="$LOCATION" mk --dataset \
        --max_time_travel_hours="$MAX_TIME_TRAVEL_HOURS" \
        --description="Auction house data: price aggregates and item reference tables" \
        "${PROJECT_ID}:${DATASET}"
fi

echo "4/7 Table: $TABLE"
if bq --project_id="$PROJECT_ID" show \
    "${PROJECT_ID}:${DATASET}.${TABLE}" >/dev/null 2>&1; then
    echo "Already exists, skipping"
else
    # All columns are NULLABLE: pandas writes optional Parquet columns, and
    # loading those into REQUIRED columns can be rejected.
    # The path is a separate argument so that Git Bash converts it for bq.
    bq --project_id="$PROJECT_ID" mk --table \
        --time_partitioning_type=DAY \
        --time_partitioning_field=snapshot_ts \
        --time_partitioning_expiration="$PARTITION_EXPIRATION_SECONDS" \
        --clustering_fields=house_id,item_id \
        --description="One row per snapshot, house, endpoint, item and variant" \
        "${PROJECT_ID}:${DATASET}.${TABLE}" \
        "$SCHEMA_FILE"
fi

echo "5/7 Granting $AGGREGATOR_SA_ID read access to the bucket only"
# --condition=None: required, because deploy_aggregation_job.sh adds a
# conditional binding to the bucket policy.
gcloud storage buckets add-iam-policy-binding "$BUCKET" \
    --member="serviceAccount:${AGGREGATOR_SA_EMAIL}" \
    --role="roles/storage.objectViewer" \
    --condition=None

echo "6/7 Granting $AGGREGATOR_SA_ID write access to the dataset only"
# SQL, because "bq add-iam-policy-binding" does not support datasets, and
# "bq update --source" would replace the whole access list. GRANT only adds.
# The backticks are escaped so that Bash does not run them as commands.
bq --project_id="$PROJECT_ID" --location="$LOCATION" query --use_legacy_sql=false <<SQL
GRANT \`roles/bigquery.dataEditor\`
ON SCHEMA \`${PROJECT_ID}\`.${DATASET}
TO "serviceAccount:${AGGREGATOR_SA_EMAIL}"
SQL

echo "7/7 Allowing $AGGREGATOR_SA_ID to run BigQuery jobs in the project"
# A deliberate exception to resource-level grants: load jobs belong to the
# project, so this role cannot be granted on a dataset. It gives no access to
# data by itself.
# --condition=None: required if the project policy has conditional bindings.
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:${AGGREGATOR_SA_EMAIL}" \
    --role="roles/bigquery.jobUser" \
    --condition=None \
    --format=none

echo
echo "Done. Check the result:"
echo "bq show --format=prettyjson ${PROJECT_ID}:${DATASET}"
echo "bq show --format=prettyjson ${PROJECT_ID}:${DATASET}.${TABLE}"
