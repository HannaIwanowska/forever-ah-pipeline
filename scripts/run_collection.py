from pathlib import Path

from google.cloud import storage

from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, get_access_token
from forever_ah_pipeline.config import load_config
from forever_ah_pipeline.pipeline import run_collection

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config" / "collection.yaml"

if __name__ == "__main__":
    config = load_config(CONFIG_PATH)
    token = get_access_token(CLIENT_ID, CLIENT_SECRET)
    bucket = storage.Client().bucket(config.bucket_name)

    saved_paths = run_collection(config=config, token=token, bucket=bucket)
    if not saved_paths:
        print("No new data since last fetch")
    else:
        for path in saved_paths:
            print(f"New data saved into: {path}")