import gzip
import json
import os
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

import pytest

# api_client reads these at import time. Setting placeholders here, before any
# test module imports it, means load_dotenv() (which does not override variables
# that are already set) never puts real credentials into the test process.
os.environ["CLIENT_ID"] = "test-client-id"
os.environ["CLIENT_SECRET"] = "test-client-secret"

SNAPSHOT_TIME = datetime(2026, 12, 20, 3, 2, 34, tzinfo=timezone.utc)


@pytest.fixture
def write_snapshot() -> Callable[..., Path]:
    """Writes {"auctions": entries} as a gzip JSON file where the collector would put it.

    The path format is spelled out here instead of taken from storage.SNAPSHOT_TS_FORMAT,
    so a wrong format in the code cannot hide behind the same format in the test.
    """

    def write(
        raw_dir: Path,
        entries: list,
        when: datetime = SNAPSHOT_TIME,
        endpoint: str = "commodities",
        house_id: int = 111,
    ) -> Path:
        path = (
            raw_dir
            / f"endpoint={endpoint}"
            / f"house={house_id}"
            / f"date={when:%Y-%m-%d}"
            / f"{when:%Y%m%dT%H%M%SZ}.json.gz"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(json.dumps({"auctions": entries}).encode("utf-8")))
        return path

    return write
