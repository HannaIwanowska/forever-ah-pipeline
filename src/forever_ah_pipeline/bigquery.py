from datetime import datetime, time, timedelta

import pandas as pd
from google.cloud import bigquery

# Longest wait for one query or load job, in seconds.
JOB_TIMEOUT = 300

# (house_id, endpoint, snapshot_ts)
SnapshotKey = tuple[int, str, datetime]

# TODO(maintainer): which snapshots the table already holds.
# {table} is replaced with the table name, because a table name cannot be a query parameter.
# Parameters: @start_ts, @end_ts (TIMESTAMP; start inclusive, end exclusive).
# Result: one row per snapshot, with the columns house_id, endpoint and snapshot_ts.
LOADED_SNAPSHOTS_SQL = """
SELECT DISTINCT house_id, endpoint, snapshot_ts
FROM `{table}`
WHERE snapshot_ts >= @start_ts AND snapshot_ts < @end_ts;
"""

# TODO(maintainer): delete all rows of the given snapshots of one house and endpoint.
# {table} is replaced with the table name.
# Parameters: @house_id (INT64), @endpoint (STRING), @snapshot_timestamps (ARRAY<TIMESTAMP>),
# @start_ts, @end_ts (TIMESTAMP; start inclusive, end exclusive): the full days that contain all of
# @snapshot_timestamps. A filter on them limits the scan to the partitions of these days.
DELETE_SNAPSHOTS_SQL = """
DELETE 
FROM `{table}`
WHERE snapshot_ts >= @start_ts AND snapshot_ts < @end_ts AND house_id = @house_id AND endpoint = @endpoint AND snapshot_ts IN UNNEST(@snapshot_timestamps);
"""


def _run_query(
    client: bigquery.Client,
    sql: str,
    table: str,
    parameters: list[bigquery.ScalarQueryParameter | bigquery.ArrayQueryParameter],
):
    if not sql.strip():
        raise NotImplementedError("Query text is empty: fill in the SQL constants in bigquery.py")
    return client.query_and_wait(
        sql.format(table=table),
        job_config=bigquery.QueryJobConfig(query_parameters=parameters),
        wait_timeout=JOB_TIMEOUT,
    )


def loaded_snapshots(
    client: bigquery.Client, table: str, start_ts: datetime, end_ts: datetime
) -> set[SnapshotKey]:
    """Keys of the snapshots with rows in the table, from start_ts (inclusive) to end_ts (exclusive)."""
    rows = _run_query(
        client,
        LOADED_SNAPSHOTS_SQL,
        table,
        [
            bigquery.ScalarQueryParameter("start_ts", "TIMESTAMP", start_ts),
            bigquery.ScalarQueryParameter("end_ts", "TIMESTAMP", end_ts),
        ],
    )
    return {(row["house_id"], row["endpoint"], row["snapshot_ts"]) for row in rows}


def delete_snapshots(
    client: bigquery.Client, table: str, house_id: int, endpoint: str, snapshot_timestamps: list[datetime]
) -> None:
    """Delete the rows of the given snapshots; snapshots without rows in the table are ignored."""
    first_day = min(snapshot_timestamps).date()
    last_day = max(snapshot_timestamps).date()
    timezone = snapshot_timestamps[0].tzinfo
    _run_query(
        client,
        DELETE_SNAPSHOTS_SQL,
        table,
        [
            bigquery.ScalarQueryParameter("house_id", "INT64", house_id),
            bigquery.ScalarQueryParameter("endpoint", "STRING", endpoint),
            bigquery.ArrayQueryParameter("snapshot_timestamps", "TIMESTAMP", snapshot_timestamps),
            bigquery.ScalarQueryParameter(
                "start_ts", "TIMESTAMP", datetime.combine(first_day, time.min, tzinfo=timezone)
            ),
            bigquery.ScalarQueryParameter(
                "end_ts", "TIMESTAMP", datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=timezone)
            ),
        ],
    )


def load_aggregates(client: bigquery.Client, table: str, aggregates: pd.DataFrame) -> None:
    """Append the rows in one load job: either all of them are added or none."""
    job_config = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
        # The table is created by infra/setup_bigquery.sh. A table created here
        # would have no partition expiration, which the 30-day storage limit needs.
        create_disposition=bigquery.CreateDisposition.CREATE_NEVER,
    )
    job = client.load_table_from_dataframe(aggregates, table, job_config=job_config)
    job.result(timeout=JOB_TIMEOUT)
