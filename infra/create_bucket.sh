gcloud storage buckets create gs://forever-ah-pipeline-raw-hi \
    --default-storage-class=STANDARD \
    --location=US-CENTRAL1 \
    --uniform-bucket-level-access \
    --public-access-prevention \
    --soft-delete-duration=0