import gzip
import json
import os
from collections.abc import Callable
from datetime import datetime, timezone

import pytest
from fakes import FakeBigQuery, FakeBucket

# api_client reads these at import time. Setting placeholders here, before any
# test module imports it, means load_dotenv() (which does not override variables
# that are already set) never puts real credentials into the test process.
os.environ["CLIENT_ID"] = "test-client-id"
os.environ["CLIENT_SECRET"] = "test-client-secret"

SNAPSHOT_TIME = datetime(2026, 12, 20, 3, 2, 34, tzinfo=timezone.utc)


@pytest.fixture
def bucket() -> FakeBucket:
    return FakeBucket()


@pytest.fixture
def warehouse() -> FakeBigQuery:
    # The table name from config/collection.yaml, which the script test reads.
    return FakeBigQuery(table="forever_ah.item_prices")


@pytest.fixture
def write_snapshot(bucket: FakeBucket) -> Callable[..., str]:
    """Writes {"auctions": entries} as a gzip JSON file to the fake bucket, where the collector would put it.

    The path format is spelled out here instead of taken from storage.SNAPSHOT_TS_FORMAT,
    so a wrong format in the code cannot hide behind the same format in the test.
    """

    def write(
        entries: list,
        when: datetime = SNAPSHOT_TIME,
        endpoint: str = "commodities",
        house_id: int = 111,
    ) -> str:
        # The Z in the file name is only text, so a time in another zone would get a wrong name.
        assert when.tzinfo == timezone.utc
        path = f"raw/endpoint={endpoint}/house={house_id}/date={when:%Y-%m-%d}/{when:%Y%m%dT%H%M%SZ}.json.gz"
        bucket.files[path] = gzip.compress(json.dumps({"auctions": entries}).encode("utf-8"))
        return path

    return write
