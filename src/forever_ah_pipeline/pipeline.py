import logging

import requests
from google.cloud.storage import Bucket

from forever_ah_pipeline.collect import fetch_snapshot
from forever_ah_pipeline.config import CollectionConfig
from forever_ah_pipeline.storage import load_state, save_state, save_snapshot

logger = logging.getLogger(__name__)


def run_collection(
    config: CollectionConfig,
    session: requests.Session,
    token: str,
    bucket: Bucket,
) -> tuple[list[str], list[str]]:
    state = load_state(bucket)
    saved_paths: list[str] = []
    failed_keys: list[str] = []
    for house_id in config.houses:
        for endpoint in config.endpoints:
            key = f"{house_id}/{endpoint}"
            try:
                snapshot = fetch_snapshot(
                    config=config,
                    session=session,
                    house_id=house_id,
                    endpoint=endpoint,
                    token=token,
                    if_modified_since=state.get(key),
                )
                if snapshot is None:
                    continue
                path = save_snapshot(bucket, snapshot)
                saved_paths.append(path)
                # Update state only after the snapshot is saved,
                # so a failed combination keeps its previous state.
                state[key] = snapshot.last_modified_header
            except Exception:
                # One failed combination must not stop the others;
                # the caller reports failed_keys and exits non-zero.
                logger.exception("Collection failed for %s", key)
                failed_keys.append(key)
    save_state(bucket, state)
    return saved_paths, failed_keys
