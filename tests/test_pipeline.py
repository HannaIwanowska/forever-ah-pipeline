"""Error handling in run_collection (per house and endpoint) and run_aggregation (per snapshot),
and which snapshots run_aggregation loads, replaces and omits. Without network, GCS or BigQuery."""

import gzip
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import cast
from unittest.mock import MagicMock

import pytest
import requests
from fakes import FakeBigQuery, FakeBucket
from google.cloud import bigquery
from google.cloud.storage import Bucket

from forever_ah_pipeline import pipeline
from forever_ah_pipeline.collect import Snapshot
from forever_ah_pipeline.config import CollectionConfig

CONFIG = CollectionConfig(
    region="eu",
    ruleset_id=2,
    houses={111: "alliance", 114: "horde"},
    endpoints=("auctions", "commodities"),
    bucket_name="test-bucket",
    aggregates_table="forever_ah.item_prices",
    bigquery_location="us-central1",
)
ALL_KEYS = ["111/auctions", "111/commodities", "114/auctions", "114/commodities"]
OLD_HEADER = "Mon, 14 Dec 2026 10:00:00 GMT"
NEW_HEADER = "Mon, 14 Dec 2026 11:00:00 GMT"


@dataclass
class FakeStorage:
    """In-memory stand-in for load_state, save_state and save_snapshot."""

    state: dict[str, str]
    saved_states: list[dict[str, str]] = field(default_factory=list)
    fail_save_for: str | None = None

    def load_state(self, bucket: Bucket) -> dict[str, str]:
        return dict(self.state)

    def save_state(self, bucket: Bucket, state: dict[str, str]) -> None:
        self.saved_states.append(dict(state))

    def save_snapshot(self, bucket: Bucket, snapshot: Snapshot) -> str:
        key = f"{snapshot.house_id}/{snapshot.endpoint}"
        if key == self.fail_save_for:
            raise RuntimeError("simulated storage failure")
        return f"path/{key}"


def fake_fetch(
    failing_key: str | None = None,
    not_modified_key: str | None = None,
) -> Callable[..., Snapshot | None]:
    def fetch_snapshot(
        config: CollectionConfig,
        session: requests.Session,
        house_id: int,
        endpoint: str,
        token: str,
        if_modified_since: str | None = None,
    ) -> Snapshot | None:
        key = f"{house_id}/{endpoint}"
        if key == failing_key:
            raise requests.ConnectionError("simulated network failure")
        if key == not_modified_key:
            return None
        return Snapshot(
            house_id=house_id,
            endpoint=endpoint,
            data={"auctions": []},
            last_modified=datetime(2026, 12, 14, 11, 0, tzinfo=timezone.utc),
            last_modified_header=NEW_HEADER,
        )

    return fetch_snapshot


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> FakeStorage:
    storage = FakeStorage(state={key: OLD_HEADER for key in ALL_KEYS})
    monkeypatch.setattr(pipeline, "load_state", storage.load_state)
    monkeypatch.setattr(pipeline, "save_state", storage.save_state)
    monkeypatch.setattr(pipeline, "save_snapshot", storage.save_snapshot)
    return storage


def run() -> tuple[list[str], list[str]]:
    # Session and bucket are placeholders: every function that would use them is faked.
    return pipeline.run_collection(
        config=CONFIG,
        session=MagicMock(spec=requests.Session),
        token="test-token",
        bucket=MagicMock(spec=Bucket),
    )


def test_fetch_failure_does_not_stop_other_combinations(monkeypatch, storage, caplog):
    monkeypatch.setattr(pipeline, "fetch_snapshot", fake_fetch(failing_key="111/commodities"))

    saved_paths, failed_keys = run()

    assert failed_keys == ["111/commodities"]
    assert saved_paths == ["path/111/auctions", "path/114/auctions", "path/114/commodities"]
    assert storage.saved_states == [
        {
            "111/auctions": NEW_HEADER,
            "111/commodities": OLD_HEADER,
            "114/auctions": NEW_HEADER,
            "114/commodities": NEW_HEADER,
        }
    ]
    assert "Collection failed for 111/commodities" in caplog.text


def test_save_failure_does_not_stop_other_combinations(monkeypatch, storage):
    monkeypatch.setattr(pipeline, "fetch_snapshot", fake_fetch())
    storage.fail_save_for = "111/commodities"

    saved_paths, failed_keys = run()

    assert failed_keys == ["111/commodities"]
    assert saved_paths == ["path/111/auctions", "path/114/auctions", "path/114/commodities"]
    assert storage.saved_states == [
        {
            "111/auctions": NEW_HEADER,
            "111/commodities": OLD_HEADER,
            "114/auctions": NEW_HEADER,
            "114/commodities": NEW_HEADER,
        }
    ]


def test_not_modified_is_neither_saved_nor_failed(monkeypatch, storage):
    monkeypatch.setattr(pipeline, "fetch_snapshot", fake_fetch(not_modified_key="114/auctions"))

    saved_paths, failed_keys = run()

    assert failed_keys == []
    assert saved_paths == ["path/111/auctions", "path/111/commodities", "path/114/commodities"]
    assert storage.saved_states[0]["114/auctions"] == OLD_HEADER


# --- run_aggregation ---------------------------------------------------------

# Valid in both endpoints: commodities read unit_price, auctions read buyout.
VALID_ENTRY = {"item": {"id": 765}, "quantity": 1, "unit_price": 100, "buyout": 100}
INVALID_ENTRY = {"item": {"id": 765}, "quantity": 0, "unit_price": 100, "buyout": 100}
# 10% of the entries are invalid, above the limit of 5%.
REJECTED_ENTRIES = [INVALID_ENTRY] + [VALID_ENTRY] * 9

DAY = date(2026, 12, 20)


def utc(day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    """A time in December 2026, in UTC."""
    return datetime(2026, 12, day, hour, minute, second, tzinfo=timezone.utc)


def entry_with_price(unit_price: int) -> dict:
    return VALID_ENTRY | {"unit_price": unit_price, "buyout": unit_price}


def aggregate(
    bucket: FakeBucket,
    warehouse: FakeBigQuery,
    start_date: date = DAY,
    end_date: date = DAY,
    recalculate: bool = False,
) -> pipeline.AggregationResult:
    return pipeline.run_aggregation(
        config=CONFIG,
        bucket=cast(Bucket, bucket),
        client=cast(bigquery.Client, warehouse),
        start_date=start_date,
        end_date=end_date,
        recalculate=recalculate,
    )


def test_aggregates_are_loaded_with_keys_of_their_snapshot(bucket, warehouse, write_snapshot):
    entries = [
        {"item": {"id": 765}, "quantity": 3, "unit_price": 100},
        {"item": {"id": 765}, "quantity": 1, "unit_price": 200},
    ]
    path = write_snapshot(entries, when=utc(20, 3, 2, 34), endpoint="commodities", house_id=114)

    result = aggregate(bucket, warehouse)

    assert result == pipeline.AggregationResult(loaded_paths=[path])
    assert warehouse.rows == [
        {
            "item_id": 765,
            "variant_key": "",
            "min_price": 100,
            "total_quantity": 4,
            "n_offers": 2,
            "p05_price": 100,
            "p10_price": 100,
            "p15_price": 100,
            "p20_price": 100,
            "median_price": 100,
            "snapshot_ts": utc(20, 3, 2, 34),
            "house_id": 114,
            "endpoint": "commodities",
        }
    ]


# --- run_aggregation: invalid entries and rejected snapshots ---


@pytest.mark.parametrize(
    ("n_entries", "n_invalid", "level", "n_loaded"),
    [
        pytest.param(100, 0, logging.INFO, 1, id="no_invalid"),
        pytest.param(200, 1, logging.INFO, 1, id="below_1_percent"),
        pytest.param(100, 1, logging.WARNING, 1, id="exactly_1_percent"),
        pytest.param(20, 1, logging.WARNING, 1, id="exactly_5_percent"),
        pytest.param(100, 6, logging.ERROR, 0, id="above_5_percent"),
    ],
)
def test_log_level_and_loading_depend_on_share_of_invalid_entries(
    bucket, warehouse, write_snapshot, caplog, n_entries, n_invalid, level, n_loaded
):
    entries = [INVALID_ENTRY] * n_invalid + [VALID_ENTRY] * (n_entries - n_invalid)
    path = write_snapshot(entries)
    caplog.set_level(logging.INFO, logger="forever_ah_pipeline.pipeline")

    result = aggregate(bucket, warehouse)

    # Exactly one log line about the snapshot, at the level set by the share of invalid entries.
    snapshot_records = [record for record in caplog.records if path in record.getMessage()]
    assert [record.levelno for record in snapshot_records] == [level]
    # All valid entries are offers of one item, so a loaded snapshot has one row.
    assert len(warehouse.rows) == n_loaded
    assert len(result.loaded_paths) == n_loaded
    assert len(result.rejected_paths) == 1 - n_loaded


def test_snapshot_above_5_percent_invalid_is_omitted_with_reason(bucket, warehouse, write_snapshot):
    path = write_snapshot(REJECTED_ENTRIES)

    result = aggregate(bucket, warehouse)

    assert result == pipeline.AggregationResult(rejected_paths=[path])
    assert warehouse.rows == []
    assert list(bucket.omitted) == [path]
    assert "(10.00%): quantity/non_positive=1" in bucket.omitted[path]["reason"]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        pytest.param(gzip.compress(b'{"auctions": []}'), "no auction entries", id="empty_auctions"),
        pytest.param(gzip.compress(b"{}"), "no auction entries", id="missing_auctions"),
        pytest.param(gzip.compress(b"[]"), "expected a JSON object", id="not_an_object"),
        pytest.param(b"not gzip", "not a gzip-compressed JSON file", id="not_gzip"),
        pytest.param(gzip.compress(b'{"auctions": []}')[:-10], "not a gzip-compressed JSON file", id="truncated"),
        pytest.param(
            gzip.compress(b'{"auctions": [{"item": {"id": 765}, "quantity": 1}]}'), "no offers left", id="only_bids"
        ),
    ],
)
def test_unusable_snapshot_is_omitted_and_not_read_again(bucket, warehouse, content, reason):
    path = "raw/endpoint=auctions/house=111/date=2026-12-20/20261220T030234Z.json.gz"
    bucket.files[path] = content

    first = aggregate(bucket, warehouse)
    bucket.downloads.clear()
    second = aggregate(bucket, warehouse)

    assert first == pipeline.AggregationResult(rejected_paths=[path])
    assert reason in bucket.omitted[path]["reason"]
    assert second == pipeline.AggregationResult()
    assert bucket.downloaded_snapshots == []
    assert warehouse.rows == []


@pytest.mark.parametrize(
    ("bad_endpoint", "good_endpoint"),
    [
        pytest.param("commodities", "auctions", id="bad_commodities"),
        # Snapshots are processed in sorted path order, auctions first:
        # this case checks that the loop goes on after a rejected snapshot.
        pytest.param("auctions", "commodities", id="bad_auctions"),
    ],
)
def test_rejected_snapshot_of_one_endpoint_does_not_stop_the_other(
    bucket, warehouse, write_snapshot, bad_endpoint, good_endpoint
):
    bad_path = write_snapshot(REJECTED_ENTRIES, endpoint=bad_endpoint)
    good_path = write_snapshot([VALID_ENTRY] * 10, endpoint=good_endpoint)

    result = aggregate(bucket, warehouse)

    assert result == pipeline.AggregationResult(loaded_paths=[good_path], rejected_paths=[bad_path])
    assert [row["endpoint"] for row in warehouse.rows] == [good_endpoint]


# --- run_aggregation: which snapshots are processed, and no duplicates ---


def test_second_run_without_new_snapshots_loads_nothing(bucket, warehouse, write_snapshot):
    # First and last second of the day in UTC: the check of the table must cover the whole day.
    for when in (utc(20, 0), utc(20, 23, 59, 59)):
        write_snapshot([VALID_ENTRY], when=when)
    aggregate(bucket, warehouse)
    rows_after_first_run = warehouse.rows
    loads_after_first_run = warehouse.load_count
    bucket.downloads.clear()

    result = aggregate(bucket, warehouse)

    assert len(rows_after_first_run) == 2
    assert warehouse.rows == rows_after_first_run
    assert warehouse.load_count == loads_after_first_run
    assert bucket.downloaded_snapshots == []
    assert result == pipeline.AggregationResult()


def test_only_new_snapshot_is_read_and_loaded(bucket, warehouse, write_snapshot):
    write_snapshot([VALID_ENTRY], when=utc(20, 3))
    aggregate(bucket, warehouse)
    new_path = write_snapshot([VALID_ENTRY], when=utc(20, 4))
    bucket.downloads.clear()

    result = aggregate(bucket, warehouse)

    assert result == pipeline.AggregationResult(loaded_paths=[new_path])
    assert bucket.downloaded_snapshots == [new_path]
    assert [row["snapshot_ts"] for row in warehouse.rows] == [utc(20, 3), utc(20, 4)]


def test_recalculation_replaces_only_rows_of_recalculated_snapshot(bucket, warehouse, write_snapshot):
    write_snapshot([entry_with_price(100)], when=utc(20, 3))
    # Each of these differs from the recalculated snapshot in one part of the key.
    other_paths = [
        write_snapshot([entry_with_price(1)], when=utc(20, 3), house_id=114),
        write_snapshot([entry_with_price(2)], when=utc(20, 3), endpoint="auctions"),
        write_snapshot([entry_with_price(3)], when=utc(20, 4)),
    ]
    aggregate(bucket, warehouse)
    assert sorted(row["min_price"] for row in warehouse.rows) == [1, 2, 3, 100]

    # Without their files the other snapshots cannot be loaded again,
    # so their rows are still there only if DELETE leaves them alone.
    for path in other_paths:
        del bucket.files[path]
    recalculated_path = write_snapshot([entry_with_price(500)], when=utc(20, 3))

    # Twice: a row that is added instead of replaced would show up as a duplicate.
    for _ in range(2):
        result = aggregate(bucket, warehouse, recalculate=True)
        assert result == pipeline.AggregationResult(loaded_paths=[recalculated_path])
        assert sorted(row["min_price"] for row in warehouse.rows) == [1, 2, 3, 500]


@pytest.mark.parametrize("recalculate", [False, True])
def test_snapshots_outside_date_range_are_not_read(bucket, warehouse, write_snapshot, recalculate):
    write_snapshot([VALID_ENTRY], when=utc(18, 23, 59, 59))
    first_path = write_snapshot([VALID_ENTRY], when=utc(19, 0))
    last_path = write_snapshot([VALID_ENTRY], when=utc(20, 23, 59, 59))
    write_snapshot([VALID_ENTRY], when=utc(21, 0))

    aggregate(bucket, warehouse, start_date=date(2026, 12, 19), end_date=date(2026, 12, 20), recalculate=recalculate)

    assert bucket.downloaded_snapshots == [first_path, last_path]
    assert [row["snapshot_ts"] for row in warehouse.rows] == [utc(19, 0), utc(20, 23, 59, 59)]


# --- run_aggregation: temporary failures ---


def test_failed_load_is_repeated_by_next_run(bucket, warehouse, write_snapshot):
    good_path = write_snapshot([VALID_ENTRY], when=utc(20, 3))
    bad_path = write_snapshot(REJECTED_ENTRIES, when=utc(20, 4))

    warehouse.fail_loads = True
    failed_run = aggregate(bucket, warehouse)

    assert sorted(failed_run.failed) == [good_path, bad_path]
    assert failed_run.loaded_paths == []
    assert warehouse.rows == []
    # A BigQuery failure says nothing about the snapshots, so none of them may be omitted.
    assert bucket.omitted == {}

    warehouse.fail_loads = False
    next_run = aggregate(bucket, warehouse)

    assert next_run == pipeline.AggregationResult(loaded_paths=[good_path], rejected_paths=[bad_path])
    assert [row["snapshot_ts"] for row in warehouse.rows] == [utc(20, 3)]


def test_failed_download_does_not_stop_others_and_is_repeated_by_next_run(bucket, warehouse, write_snapshot):
    failing_path = write_snapshot([VALID_ENTRY], when=utc(20, 3))
    good_path = write_snapshot([VALID_ENTRY], when=utc(20, 4))

    bucket.failing_downloads = {failing_path}
    failed_run = aggregate(bucket, warehouse)

    assert failed_run == pipeline.AggregationResult(loaded_paths=[good_path], failed=[failing_path])
    assert bucket.omitted == {}

    bucket.failing_downloads = set()
    next_run = aggregate(bucket, warehouse)

    assert next_run == pipeline.AggregationResult(loaded_paths=[failing_path])
    assert [row["snapshot_ts"] for row in warehouse.rows] == [utc(20, 3), utc(20, 4)]


# --- run_aggregation: recalculation after a change in the code ---


def test_recalculation_recovers_omitted_snapshot(bucket, warehouse, write_snapshot, monkeypatch):
    path = write_snapshot(REJECTED_ENTRIES)
    aggregate(bucket, warehouse)
    assert list(bucket.omitted) == [path]

    # Stands for a change in the validation that accepts the snapshot.
    monkeypatch.setattr(pipeline, "INVALID_SHARE_ERROR", 0.5)
    result = aggregate(bucket, warehouse, recalculate=True)

    assert result == pipeline.AggregationResult(loaded_paths=[path])
    assert len(warehouse.rows) == 1
    assert bucket.omitted == {}


def test_recalculation_that_rejects_loaded_snapshot_deletes_its_rows(
    bucket, warehouse, write_snapshot, monkeypatch, caplog
):
    path = write_snapshot(REJECTED_ENTRIES)
    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "INVALID_SHARE_ERROR", 0.5)
        aggregate(bucket, warehouse)
    assert len(warehouse.rows) == 1

    first = aggregate(bucket, warehouse, recalculate=True)

    assert first == pipeline.AggregationResult(rejected_paths=[path])
    assert warehouse.rows == []
    assert list(bucket.omitted) == [path]

    # Rejected again: already known, so it is only a warning and not a new problem.
    caplog.clear()
    second = aggregate(bucket, warehouse, recalculate=True)

    assert second == pipeline.AggregationResult()
    records = [record for record in caplog.records if path in record.getMessage()]
    assert [record.levelno for record in records] == [logging.WARNING]
