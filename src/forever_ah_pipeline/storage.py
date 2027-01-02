import gzip
import json
import zlib
from datetime import date, datetime, timedelta, timezone
from dataclasses import dataclass
from pathlib import PurePath

from google.api_core.exceptions import NotFound
from google.cloud.storage import Bucket

from forever_ah_pipeline.collect import Snapshot

STATE_PATH = "state/last_modified.json"
# Must match OMITTED_OBJECT in infra/deploy_aggregation_job.sh: the aggregation job may write only this object.
OMITTED_PATH = "state/omitted.json"
# Raw snapshots are deleted from the bucket after 29 days, so older entries have no use.
OMITTED_RETENTION = timedelta(days=30)
SNAPSHOT_TS_FORMAT = "%Y%m%dT%H%M%SZ"


class UnreadableSnapshotError(Exception):
    """The snapshot file was downloaded, but its content is not a gzip-compressed JSON object."""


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


def load_omitted(bucket: Bucket) -> dict[str, dict[str, str]]:
    """Snapshots not to be processed again: path -> {"reason": ..., "omitted_at": ISO time in UTC}."""
    try:
        content = bucket.blob(OMITTED_PATH).download_as_text()
    except NotFound:
        return {}
    return json.loads(content)


def save_omitted(bucket: Bucket, omitted: dict[str, dict[str, str]]) -> None:
    """Overwrite the list of omitted snapshots, without entries older than OMITTED_RETENTION."""
    oldest = datetime.now(timezone.utc) - OMITTED_RETENTION
    recent = {
        path: entry for path, entry in omitted.items() if datetime.fromisoformat(entry["omitted_at"]) >= oldest
    }
    bucket.blob(OMITTED_PATH).upload_from_string(json.dumps(recent, indent=2), content_type="application/json")


def list_snapshots(bucket: Bucket, house_id: int, endpoint: str, start_date: date, end_date: date) -> list[str]:
    """Paths of the raw snapshots of one house and endpoint, from start_date to end_date (inclusive, UTC)."""
    prefix = f"raw/endpoint={endpoint}/house={house_id}/"
    # Object names sort by date, so the offsets limit the listing to the requested days.
    # end_offset is exclusive, hence the day after end_date.
    blobs = bucket.list_blobs(
        prefix=prefix,
        start_offset=f"{prefix}date={start_date:%Y-%m-%d}",
        end_offset=f"{prefix}date={end_date + timedelta(days=1):%Y-%m-%d}",
    )
    return sorted(blob.name for blob in blobs)


def load_snapshot(bucket: Bucket, path: str) -> dict:
    # Outside the try block: a failed download may succeed next time, unreadable content will not.
    payload = bucket.blob(path).download_as_bytes()
    try:
        snapshot = json.loads(gzip.decompress(payload))
    except (OSError, EOFError, zlib.error, ValueError) as error:
        raise UnreadableSnapshotError(f"not a gzip-compressed JSON file ({type(error).__name__})") from error
    if not isinstance(snapshot, dict):
        raise UnreadableSnapshotError(f"expected a JSON object, got {type(snapshot).__name__}")
    return snapshot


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
