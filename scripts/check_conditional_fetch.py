from pathlib import Path

from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, get_access_token
from forever_ah_pipeline.collect import fetch_all_snapshots
from forever_ah_pipeline.config import load_config

ROOT_PATH = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT_PATH / "config" / "collection.yaml"


if __name__ == "__main__":
    config = load_config(CONFIG_PATH)
    token = get_access_token(CLIENT_ID, CLIENT_SECRET)

    first = fetch_all_snapshots(config=config, token=token, last_modified={})
    print(len(first))
    last_modified = {f"{s.house_id}/{s.endpoint}": s.last_modified_header for s in first}
    print(last_modified)

    second = fetch_all_snapshots(config=config, token=token, last_modified=last_modified)
    print(len(second))

