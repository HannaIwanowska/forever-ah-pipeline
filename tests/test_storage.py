"""Snapshot and aggregate paths: format, UTC dates and round trips, without GCS."""

from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath
from unittest.mock import MagicMock

import pytest
from google.cloud.storage import Bucket

from forever_ah_pipeline.collect import Snapshot
from forever_ah_pipeline.storage import SnapshotInfo, aggregates_path, parse_snapshot_path, save_snapshot


def make_snapshot(last_modified: datetime, endpoint: str = "commodities", house_id: int = 111) -> Snapshot:
    return Snapshot(
        house_id=house_id,
        endpoint=endpoint,
        data={"auctions": []},
        last_modified=last_modified,
        last_modified_header="not used by save_snapshot",
    )


def test_save_snapshot_writes_to_path_with_endpoint_house_date_and_time():
    bucket = MagicMock(spec=Bucket)
    snapshot = make_snapshot(datetime(2026, 12, 20, 3, 2, 34, tzinfo=timezone.utc))

    path = save_snapshot(bucket, snapshot)

    expected = "raw/endpoint=commodities/house=111/date=2026-12-20/20261220T030234Z.json.gz"
    assert path == expected
    bucket.blob.assert_called_once_with(expected)


def test_save_snapshot_uses_utc_date_for_snapshot_just_before_midnight():
    bucket = MagicMock(spec=Bucket)
    # 00:30 on 21 December at UTC+1 is 23:30 on 20 December in UTC.
    utc_plus_one = timezone(timedelta(hours=1))
    snapshot = make_snapshot(datetime(2026, 12, 21, 0, 30, tzinfo=utc_plus_one), endpoint="auctions")

    path = save_snapshot(bucket, snapshot)

    assert path == "raw/endpoint=auctions/house=111/date=2026-12-20/20261220T233000Z.json.gz"


def test_parse_snapshot_path_returns_time_in_utc():
    path = PurePosixPath("raw/endpoint=auctions/house=111/date=2026-12-20/20261220T233000Z.json.gz")

    info = parse_snapshot_path(path)

    assert info.snapshot_ts == datetime(2026, 12, 20, 23, 30, tzinfo=timezone.utc)
    # == compares points in time only, so check the time zone itself as well.
    assert info.snapshot_ts.tzinfo == timezone.utc


def test_path_from_save_snapshot_parses_back_to_same_snapshot():
    bucket = MagicMock(spec=Bucket)
    last_modified = datetime(2026, 12, 20, 3, 2, 34, tzinfo=timezone.utc)
    snapshot = make_snapshot(last_modified, endpoint="auctions", house_id=114)

    info = parse_snapshot_path(PurePosixPath(save_snapshot(bucket, snapshot)))

    assert info == SnapshotInfo(endpoint="auctions", house_id=114, snapshot_ts=last_modified)


def test_aggregates_path_matches_raw_snapshot_path():
    raw_path = PurePosixPath("raw/endpoint=commodities/house=111/date=2026-12-20/20261220T030234Z.json.gz")

    path = aggregates_path(parse_snapshot_path(raw_path))

    assert path == "aggregates/endpoint=commodities/house=111/date=2026-12-20/20261220T030234Z.parquet"


@pytest.mark.parametrize(
    ("path", "message"),
    [
        pytest.param(
            "raw/house=111/date=2026-12-20/20261220T030234Z.json.gz",
            "no endpoint= part",
            id="no_endpoint",
        ),
        pytest.param(
            "raw/endpoint=auctions/date=2026-12-20/20261220T030234Z.json.gz",
            "no house= part",
            id="no_house",
        ),
        pytest.param(
            "raw/endpoint=auctions/house=111/date=2026-12-20/latest.json.gz",
            "not a .* timestamp",
            id="name_not_timestamp",
        ),
    ],
)
def test_parse_snapshot_path_rejects_invalid_path(path, message):
    with pytest.raises(ValueError, match=message) as error:
        parse_snapshot_path(PurePosixPath(path))

    assert path in str(error.value)
