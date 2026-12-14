from google.cloud.storage import Bucket

from forever_ah_pipeline.collect import fetch_all_snapshots
from forever_ah_pipeline.config import CollectionConfig
from forever_ah_pipeline.storage import load_state, save_state, save_snapshot


def run_collection(config: CollectionConfig, token: str, bucket: Bucket) -> list[str]:
    state = load_state(bucket)
    snapshots = fetch_all_snapshots(config=config, token=token, last_modified=state)
    path_list = []
    for snapshot in snapshots:
        path = save_snapshot(bucket, snapshot)
        state[f"{snapshot.house_id}/{snapshot.endpoint}"] = snapshot.last_modified_header
        path_list.append(path)
    save_state(bucket, state)
    return path_list