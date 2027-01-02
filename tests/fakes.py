"""In-memory stand-ins for the Cloud Storage bucket and the BigQuery client; no network or cloud access."""

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

OMITTED_PATH = "state/omitted.json"
TABLE_SCHEMA_PATH = Path(__file__).resolve().parents[1] / "infra" / "item_prices_schema.json"
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MICROSECOND = timedelta(microseconds=1)


class FakeBlob:
    def __init__(self, bucket: "FakeBucket", name: str) -> None:
        self.bucket = bucket
        self.name = name

    def download_as_bytes(self) -> bytes:
        self.bucket.downloads.append(self.name)
        if self.name in self.bucket.failing_downloads:
            raise ConnectionError("simulated download failure")
        if self.name not in self.bucket.files:
            raise NotFound(f"No such object: {self.name}")
        return self.bucket.files[self.name]

    def download_as_text(self) -> str:
        return self.download_as_bytes().decode("utf-8")

    def upload_from_string(self, data: bytes | str, content_type: str) -> None:
        self.bucket.files[self.name] = data.encode("utf-8") if isinstance(data, str) else data


class FakeBucket:
    """Objects as a dict: name -> content."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.downloads: list[str] = []
        self.failing_downloads: set[str] = set()

    def blob(self, name: str) -> FakeBlob:
        return FakeBlob(self, name)

    def list_blobs(self, prefix: str, start_offset: str, end_offset: str) -> list[FakeBlob]:
        # As in Cloud Storage: names are compared as text, start_offset is inclusive, end_offset exclusive.
        return [
            self.blob(name) for name in self.files if name.startswith(prefix) and start_offset <= name < end_offset
        ]

    @property
    def downloaded_snapshots(self) -> list[str]:
        return [name for name in self.downloads if name.startswith("raw/")]

    @property
    def omitted(self) -> dict[str, dict[str, str]]:
        """Content of the omitted list; empty if the file does not exist."""
        return json.loads(self.files.get(OMITTED_PATH, b"{}"))


def _to_sql(value: object) -> object:
    """SQLite has no timestamp type, so timestamps are stored as microseconds since 1970 (UTC)."""
    if isinstance(value, datetime):
        assert value.tzinfo is not None, f"Timestamp without a time zone: {value}"
        return int((value - EPOCH) // MICROSECOND)
    return value


class FakeLoadJob:
    def __init__(self, client: "FakeBigQuery", rows: list[tuple]) -> None:
        self.client = client
        self.rows = rows

    def result(self, timeout: float) -> None:
        # As in BigQuery, a failed load job raises here and adds no rows.
        if self.client.fail_loads:
            raise ConnectionError("simulated load failure")
        self.client.insert(self.rows)


class FakeBigQuery:
    """One table in an in-memory SQLite database, with the columns of the real table schema.

    It runs the real query texts from forever_ah_pipeline.bigquery, so the tests check their logic.
    It does not check BigQuery syntax, permissions or partition expiration.
    """

    def __init__(self, table: str) -> None:
        self.table = table
        self.fail_loads = False
        self.load_count = 0
        schema = json.loads(TABLE_SCHEMA_PATH.read_text(encoding="utf-8"))
        self.columns = [column["name"] for column in schema]
        self.timestamp_columns = {column["name"] for column in schema if column["type"] == "TIMESTAMP"}
        self.connection = sqlite3.connect(":memory:")
        # In SQLite the backticks make the whole "dataset.table" a single table name.
        self.connection.execute(f"CREATE TABLE `{table}` ({', '.join(self.columns)})")

    def query_and_wait(self, sql: str, job_config: bigquery.QueryJobConfig, wait_timeout: float) -> list[dict]:
        parameters: dict[str, object] = {}
        for parameter in job_config.query_parameters:
            if isinstance(parameter, bigquery.ArrayQueryParameter):
                parameters[parameter.name] = json.dumps([_to_sql(value) for value in parameter.values])
            else:
                parameters[parameter.name] = _to_sql(parameter.value)
        # The only change to the query text: SQLite has no UNNEST, so arrays are passed as JSON.
        sql = re.sub(r"UNNEST\((@\w+)\)", r"(SELECT value FROM json_each(\1))", sql)
        return self._fetch(sql, parameters)

    def load_table_from_dataframe(
        self, dataframe: pd.DataFrame, destination: str, job_config: bigquery.LoadJobConfig
    ) -> FakeLoadJob:
        assert destination == self.table
        # WRITE_TRUNCATE would delete all other snapshots;
        # a table created by the load job would have no partition expiration.
        assert job_config.write_disposition == "WRITE_APPEND"
        assert job_config.create_disposition == "CREATE_NEVER"
        assert set(dataframe.columns) == set(self.columns)
        rows = zip(*(dataframe[column].tolist() for column in self.columns))
        return FakeLoadJob(self, [tuple(_to_sql(value) for value in row) for row in rows])

    def insert(self, rows: list[tuple]) -> None:
        placeholders = ", ".join("?" for _ in self.columns)
        self.connection.executemany(f"INSERT INTO `{self.table}` VALUES ({placeholders})", rows)
        self.load_count += 1

    @property
    def rows(self) -> list[dict]:
        """All rows of the table, in a fixed order."""
        return self._fetch(
            f"SELECT * FROM `{self.table}` ORDER BY snapshot_ts, house_id, endpoint, item_id, variant_key", {}
        )

    def _fetch(self, sql: str, parameters: dict[str, object]) -> list[dict]:
        cursor = self.connection.execute(sql, parameters)
        if cursor.description is None:  # DELETE returns no rows.
            return []
        names = [column[0] for column in cursor.description]
        return [
            {
                name: EPOCH + value * MICROSECOND if name in self.timestamp_columns else value
                for name, value in zip(names, row)
            }
            for row in cursor.fetchall()
        ]
