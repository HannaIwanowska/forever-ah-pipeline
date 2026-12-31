import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from itertools import groupby
from pathlib import PurePosixPath

import pandas as pd
import requests
from google.cloud import bigquery
from google.cloud.storage import Bucket

from forever_ah_pipeline.aggregate import OfferStats, aggregate_offers, offers_to_frame
from forever_ah_pipeline.bigquery import SnapshotKey, delete_snapshots, load_aggregates, loaded_snapshots
from forever_ah_pipeline.collect import fetch_snapshot
from forever_ah_pipeline.config import CollectionConfig
from forever_ah_pipeline.storage import (
    SnapshotInfo,
    UnreadableSnapshotError,
    list_snapshots,
    load_omitted,
    load_snapshot,
    load_state,
    parse_snapshot_path,
    save_omitted,
    save_snapshot,
    save_state,
)

# Share of invalid entries among all entries of a snapshot:
# from INVALID_SHARE_WARNING on, a warning is logged and the aggregates are still saved;
# above INVALID_SHARE_ERROR, the snapshot is rejected and its aggregates are not saved.
INVALID_SHARE_WARNING = 0.01
INVALID_SHARE_ERROR = 0.05

logger = logging.getLogger(__name__)


class SnapshotRejectedError(Exception):
    """The content of a snapshot cannot be used, so processing it again would give the same result."""


@dataclass
class AggregationResult:
    loaded_paths: list[str] = field(default_factory=list)
    # Rejected for the first time; snapshots that were already on the omitted list are not included.
    rejected_paths: list[str] = field(default_factory=list)
    # Snapshot paths, or "house_id/endpoint" if the snapshots could not even be listed.
    failed: list[str] = field(default_factory=list)


def run_collection(
    config: CollectionConfig,
    session: requests.Session,
    token: str,
    bucket: Bucket,
) -> tuple[list[str], list[str]]:
    state = load_state(bucket)
    saved_paths: list[str] = []
    failed_keys: list[str] = []
    for house_id in config.houses:
        for endpoint in config.endpoints:
            key = f"{house_id}/{endpoint}"
            try:
                snapshot = fetch_snapshot(
                    config=config,
                    session=session,
                    house_id=house_id,
                    endpoint=endpoint,
                    token=token,
                    if_modified_since=state.get(key),
                )
                if snapshot is None:
                    continue
                path = save_snapshot(bucket, snapshot)
                saved_paths.append(path)
                # Update state only after the snapshot is saved,
                # so a failed combination keeps its previous state.
                state[key] = snapshot.last_modified_header
            except Exception:
                # One failed combination must not stop the others;
                # the caller reports failed_keys and exits non-zero.
                logger.exception("Collection failed for %s", key)
                failed_keys.append(key)
    save_state(bucket, state)
    return saved_paths, failed_keys


def _format_invalid_reasons(reasons: Counter[tuple[str, str]]) -> str:
    """Counter({("quantity", "missing"): 3}) -> "quantity/missing=3", most frequent first."""
    return ", ".join(f"{field}/{reason}={count}" for (field, reason), count in reasons.most_common())


def _check_offer_stats(path: str, stats: OfferStats) -> None:
    """Log one line with the entry counts of a snapshot, or raise SnapshotRejectedError.

    A rejection is not logged here: the caller logs it, at a level that depends on whether it is new.
    """
    counts = f"{stats.total_entries} entries, {stats.skipped_bids} bids skipped"
    if stats.invalid_entries == 0:
        summary = f"{counts}, no invalid entries"
        share = 0.0
    else:
        share = stats.invalid_entries / stats.total_entries
        summary = (
            f"{counts}, {stats.invalid_entries} invalid entries ({share:.2%}): "
            f"{_format_invalid_reasons(stats.invalid_reasons)}"
        )

    if share > INVALID_SHARE_ERROR:
        raise SnapshotRejectedError(summary)
    if stats.skipped_bids + stats.invalid_entries == stats.total_entries:
        # Without rows in the table, the snapshot would look missing in every run.
        raise SnapshotRejectedError(f"{summary}; no offers left")
    level = logging.WARNING if share >= INVALID_SHARE_WARNING else logging.INFO
    logger.log(level, "%s: %s", path, summary)


def _aggregate_snapshot(bucket: Bucket, path: str, info: SnapshotInfo) -> pd.DataFrame:
    """Aggregates of one raw snapshot; raises SnapshotRejectedError if its content cannot be used."""
    try:
        snapshot = load_snapshot(bucket, path)
    except UnreadableSnapshotError as error:
        raise SnapshotRejectedError(str(error)) from error
    try:
        offers, stats = offers_to_frame(snapshot, info.endpoint)
    except ValueError as error:
        raise SnapshotRejectedError(str(error)) from error
    _check_offer_stats(path, stats)
    return aggregate_offers(offers, info.snapshot_ts, info.house_id, info.endpoint)


def _process_batch(
    config: CollectionConfig,
    bucket: Bucket,
    client: bigquery.Client,
    house_id: int,
    endpoint: str,
    batch: list[tuple[str, SnapshotInfo]],
    omitted: dict[str, dict[str, str]],
    result: AggregationResult,
) -> None:
    """Replace the table rows of a batch of snapshots of one house and endpoint; updates omitted and result."""
    frames: dict[str, pd.DataFrame] = {}
    rejected: dict[str, str] = {}
    timestamps: list[datetime] = []
    for path, info in batch:
        try:
            frames[path] = _aggregate_snapshot(bucket, path, info)
        except SnapshotRejectedError as error:
            rejected[path] = str(error)
        except Exception:
            # One failed snapshot must not stop the others;
            # the caller reports the failures and exits non-zero.
            logger.exception("Aggregation failed for %s", path)
            result.failed.append(path)
            continue
        timestamps.append(info.snapshot_ts)
    if not timestamps:
        return

    try:
        # Rejected snapshots are deleted as well: a recalculation can reject
        # a snapshot that an earlier version of the code has loaded.
        delete_snapshots(client, config.aggregates_table, house_id, endpoint, timestamps)
        if frames:
            load_aggregates(client, config.aggregates_table, pd.concat(frames.values(), ignore_index=True))
    except Exception:
        # Not added to omitted, so the next run tries the whole batch again.
        paths = [*frames, *rejected]
        logger.exception("Writing to BigQuery failed for: %s", ", ".join(paths))
        result.failed.extend(paths)
        return

    for path in frames:
        result.loaded_paths.append(path)
        omitted.pop(path, None)
    for path, reason in rejected.items():
        if path in omitted:
            logger.warning("%s rejected again: %s", path, reason)
        else:
            logger.error("%s rejected: %s", path, reason)
            result.rejected_paths.append(path)
        omitted[path] = {"reason": reason, "omitted_at": datetime.now(timezone.utc).isoformat()}


def run_aggregation(
    config: CollectionConfig,
    bucket: Bucket,
    client: bigquery.Client,
    start_date: date,
    end_date: date,
    recalculate: bool,
) -> AggregationResult:
    """Load the aggregates of the raw snapshots from start_date to end_date (inclusive, UTC) into BigQuery.

    By default only snapshots that are neither in the table nor on the omitted list are processed.
    With recalculate=True all of them are, and their rows in the table are replaced.
    """
    omitted = load_omitted(bucket)
    omitted_before = dict(omitted)
    skipped_keys: set[SnapshotKey] = set()
    if not recalculate:
        start_ts = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
        end_ts = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
        skipped_keys = loaded_snapshots(client, config.aggregates_table, start_ts, end_ts)

    result = AggregationResult()
    for house_id in config.houses:
        for endpoint in config.endpoints:
            key = f"{house_id}/{endpoint}"
            try:
                paths = list_snapshots(bucket, house_id, endpoint, start_date, end_date)
                snapshots = [(path, parse_snapshot_path(PurePosixPath(path))) for path in paths]
            except Exception:
                logger.exception("Listing snapshots failed for %s", key)
                result.failed.append(key)
                continue

            pending = [
                (path, info)
                for path, info in snapshots
                if recalculate or (path not in omitted and (house_id, endpoint, info.snapshot_ts) not in skipped_keys)
            ]
            logger.info("%s: %d snapshots in the bucket, %d to process", key, len(snapshots), len(pending))

            # One batch per day: far fewer BigQuery jobs than one per snapshot. The number of load
            # jobs per table and day is limited, and a long recalculation has thousands of snapshots.
            # groupby needs sorted input; paths sort by time.
            for _, batch in groupby(pending, key=lambda snapshot: snapshot[1].snapshot_ts.date()):
                _process_batch(config, bucket, client, house_id, endpoint, list(batch), omitted, result)

    if omitted != omitted_before:
        save_omitted(bucket, omitted)
    return result
