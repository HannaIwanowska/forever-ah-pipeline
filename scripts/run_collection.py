import logging
import sys
from pathlib import Path

from google.cloud import storage

from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, create_session, get_access_token
from forever_ah_pipeline.config import load_config
from forever_ah_pipeline.pipeline import run_collection

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config" / "collection.yaml"

logger = logging.getLogger(__name__)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    config = load_config(CONFIG_PATH)
    session = create_session()
    token = get_access_token(session, CLIENT_ID, CLIENT_SECRET)
    bucket = storage.Client().bucket(config.bucket_name)

    saved_paths, failed_keys = run_collection(config=config, session=session, token=token, bucket=bucket)
    for path in saved_paths:
        logger.info("New data saved into: %s", path)
    if not saved_paths and not failed_keys:
        logger.info("No new data since last fetch")
    if failed_keys:
        logger.error("Collection failed for: %s", ", ".join(failed_keys))
        sys.exit(1)
