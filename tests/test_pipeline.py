"""Error handling in run_collection (per house and endpoint) and run_aggregation (per snapshot),
without network or GCS."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pandas as pd
import pytest
import requests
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


def aggregate(tmp_path: Path) -> tuple[list[Path], list[Path]]:
    return pipeline.run_aggregation(raw_dir=tmp_path / "raw", out_dir=tmp_path / "out")


def test_aggregates_are_saved_under_path_of_snapshot_time(tmp_path, write_snapshot):
    write_snapshot(tmp_path / "raw", [VALID_ENTRY], when=datetime(2026, 12, 20, 3, 2, 34, tzinfo=timezone.utc))

    saved_paths, failed_paths = aggregate(tmp_path)

    expected = tmp_path / "out/aggregates/endpoint=commodities/house=111/date=2026-12-20/20261220T030234Z.parquet"
    assert saved_paths == [expected]
    assert failed_paths == []
    assert expected.is_file()


@pytest.mark.parametrize(
    ("n_entries", "n_invalid", "level", "n_saved"),
    [
        pytest.param(100, 0, logging.INFO, 1, id="no_invalid"),
        pytest.param(200, 1, logging.INFO, 1, id="below_1_percent"),
        pytest.param(100, 1, logging.WARNING, 1, id="exactly_1_percent"),
        pytest.param(20, 1, logging.WARNING, 1, id="exactly_5_percent"),
        pytest.param(100, 6, logging.ERROR, 0, id="above_5_percent"),
    ],
)
def test_log_level_and_saving_depend_on_share_of_invalid_entries(
    tmp_path, write_snapshot, caplog, n_entries, n_invalid, level, n_saved
):
    entries = [INVALID_ENTRY] * n_invalid + [VALID_ENTRY] * (n_entries - n_invalid)
    raw_path = write_snapshot(tmp_path / "raw", entries)
    caplog.set_level(logging.INFO, logger="forever_ah_pipeline.pipeline")

    saved_paths, failed_paths = aggregate(tmp_path)

    # Exactly one log line about the snapshot, at the level set by the share of invalid entries.
    snapshot_records = [record for record in caplog.records if str(raw_path) in record.getMessage()]
    assert [record.levelno for record in snapshot_records] == [level]
    assert len(saved_paths) == n_saved
    assert len(failed_paths) == 1 - n_saved


def test_snapshot_above_5_percent_invalid_is_not_saved(tmp_path, write_snapshot):
    raw_path = write_snapshot(tmp_path / "raw", [INVALID_ENTRY] + [VALID_ENTRY] * 9)

    saved_paths, failed_paths = aggregate(tmp_path)

    assert saved_paths == []
    assert failed_paths == [raw_path]
    assert list((tmp_path / "out").rglob("*.parquet")) == []


def test_rerun_overwrites_aggregates_instead_of_duplicating(tmp_path, write_snapshot):
    # The first check finds only the 03:00 snapshot; the second one finds the 04:00 one as well.
    write_snapshot(tmp_path / "raw", [VALID_ENTRY], when=datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc))
    aggregate(tmp_path)
    write_snapshot(tmp_path / "raw", [VALID_ENTRY], when=datetime(2026, 12, 20, 4, 0, tzinfo=timezone.utc))

    _, failed_paths = aggregate(tmp_path)

    assert failed_paths == []
    files = sorted((tmp_path / "out").rglob("*.parquet"))
    assert [file.name for file in files] == ["20261220T030000Z.parquet", "20261220T040000Z.parquet"]
    rows = pd.concat([pd.read_parquet(file) for file in files])
    assert len(rows) == 2
    assert not rows.duplicated(["snapshot_ts", "house_id", "endpoint", "item_id", "variant_key"]).any()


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
    tmp_path, write_snapshot, bad_endpoint, good_endpoint
):
    bad_path = write_snapshot(tmp_path / "raw", [INVALID_ENTRY] + [VALID_ENTRY] * 9, endpoint=bad_endpoint)
    write_snapshot(tmp_path / "raw", [VALID_ENTRY] * 10, endpoint=good_endpoint)

    saved_paths, failed_paths = aggregate(tmp_path)

    assert failed_paths == [bad_path]
    assert saved_paths == [
        tmp_path / f"out/aggregates/endpoint={good_endpoint}/house=111/date=2026-12-20/20261220T030234Z.parquet"
    ]
