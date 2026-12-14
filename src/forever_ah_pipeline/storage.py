import gzip
import json
from datetime import timezone

from google.api_core.exceptions import NotFound
from google.cloud.storage import Bucket

from forever_ah_pipeline.collect import Snapshot

STATE_PATH = "state/last_modified.json"


def load_state(bucket: Bucket) -> dict[str, str]:
    blob = bucket.blob(STATE_PATH)
    try:
        content = blob.download_as_text()
    except NotFound:
        return {}
    return json.loads(content)


def save_state(bucket: Bucket, state: dict[str, str]) -> None:
    blob = bucket.blob(STATE_PATH)
    blob.upload_from_string(json.dumps(state), content_type="application/json")


def save_snapshot(bucket: Bucket, snapshot: Snapshot) -> str:
    timestamp = snapshot.last_modified.astimezone(timezone.utc)
    path = (
        f"raw/endpoint={snapshot.endpoint}/house={snapshot.house_id}/"
        f"date={timestamp:%Y-%m-%d}/{timestamp:%Y%m%dT%H%M%SZ}.json.gz"
    )
    payload = gzip.compress(json.dumps(snapshot.data).encode("utf-8"))
    bucket.blob(path).upload_from_string(payload, content_type="application/gzip")
    return path
