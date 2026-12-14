"""Per-combination error handling in run_collection, without network or GCS."""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from unittest.mock import MagicMock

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
