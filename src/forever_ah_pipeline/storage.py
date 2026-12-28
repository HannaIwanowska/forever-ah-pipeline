import gzip
import json
from datetime import timezone, datetime
from dataclasses import dataclass
from pathlib import PurePath, Path

from google.api_core.exceptions import NotFound
from google.cloud.storage import Bucket

from forever_ah_pipeline.collect import Snapshot

STATE_PATH = "state/last_modified.json"
SNAPSHOT_TS_FORMAT = "%Y%m%dT%H%M%SZ"


@dataclass
class SnapshotInfo:
    endpoint: str
    house_id: int
    snapshot_ts: datetime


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
        f"date={timestamp:%Y-%m-%d}/{timestamp.strftime(SNAPSHOT_TS_FORMAT)}.json.gz"
    )
    payload = gzip.compress(json.dumps(snapshot.data).encode("utf-8"))
    bucket.blob(path).upload_from_string(payload, content_type="application/gzip")
    return path


def load_snapshot(path: Path) -> dict:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def parse_snapshot_path(path: PurePath) -> SnapshotInfo:
    """raw/endpoint=auctions/house=111/date=2026-12-20/20261220T030234Z.json.gz -> SnapshotInfo"""
    fields = {}
    for part in path.parts:
        if "=" in part:
            key, value = part.split("=", 1)
            fields[key] = value
    for key in ("endpoint", "house"):
        if key not in fields:
            raise ValueError(f"Snapshot path has no {key}= part: {path}")
    ts_text = path.name.removesuffix(".json.gz")
    try:
        snapshot_ts = datetime.strptime(ts_text, SNAPSHOT_TS_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError as error:
        raise ValueError(f"Snapshot file name is not a {SNAPSHOT_TS_FORMAT} timestamp: {path}") from error
    return SnapshotInfo(
        endpoint=fields["endpoint"],
        house_id=int(fields["house"]),
        snapshot_ts=snapshot_ts,
    )


def aggregates_path(info: SnapshotInfo) -> str:
    """SnapshotInfo -> aggregates/endpoint=.../house=.../date=YYYY-MM-DD/YYYYMMDDTHHMMSSZ.parquet"""
    date = info.snapshot_ts.strftime("%Y-%m-%d")
    ts = info.snapshot_ts.strftime(SNAPSHOT_TS_FORMAT) 
    return f"aggregates/endpoint={info.endpoint}/house={info.house_id}/date={date}/{ts}.parquet"