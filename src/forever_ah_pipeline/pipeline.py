import logging
from collections import Counter
from pathlib import Path

import requests
from google.cloud.storage import Bucket

from forever_ah_pipeline.aggregate import OfferStats, aggregate_offers, offers_to_frame
from forever_ah_pipeline.collect import fetch_snapshot
from forever_ah_pipeline.config import CollectionConfig
from forever_ah_pipeline.storage import (
    aggregates_path,
    load_snapshot,
    load_state,
    parse_snapshot_path,
    save_snapshot,
    save_state,
)

# Share of invalid entries among all entries of a snapshot:
# from INVALID_SHARE_WARNING on, a warning is logged and the aggregates are still saved;
# above INVALID_SHARE_ERROR, an error is logged and the aggregates of the snapshot are not saved.
INVALID_SHARE_WARNING = 0.01
INVALID_SHARE_ERROR = 0.05

logger = logging.getLogger(__name__)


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


def _check_offer_stats(raw_path: Path, stats: OfferStats) -> bool:
    """Log one line with the entry counts of a snapshot; return whether its aggregates may be saved."""
    counts = f"{raw_path}: {stats.total_entries} entries, {stats.skipped_bids} bids skipped"
    if stats.invalid_entries == 0:
        logger.info("%s, no invalid entries", counts)
        return True

    share = stats.invalid_entries / stats.total_entries
    summary = (
        f"{counts}, {stats.invalid_entries} invalid entries ({share:.2%}): "
        f"{_format_invalid_reasons(stats.invalid_reasons)}"
    )
    if share > INVALID_SHARE_ERROR:
        logger.error("%s; aggregates not saved", summary)
        return False
    if share >= INVALID_SHARE_WARNING:
        logger.warning("%s", summary)
    else:
        logger.info("%s", summary)
    return True


def run_aggregation(raw_dir: Path, out_dir: Path) -> tuple[list[Path], list[Path]]:
    saved_paths: list[Path] = []
    failed_paths: list[Path] = []
    for raw_path in sorted(raw_dir.glob("**/*.json.gz")):
        try:
            info = parse_snapshot_path(raw_path.relative_to(raw_dir))
            snapshot = load_snapshot(raw_path)
            offers, stats = offers_to_frame(snapshot, info.endpoint)
            if not _check_offer_stats(raw_path, stats):
                failed_paths.append(raw_path)
                continue
            agg = aggregate_offers(offers, info.snapshot_ts, info.house_id, info.endpoint)
            out_path = out_dir / aggregates_path(info)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            agg.to_parquet(out_path, index=False)
            saved_paths.append(out_path)
        except Exception:
            # One failed snapshot must not stop the others;
            # the caller reports failed_paths and exits non-zero.
            logger.exception("Aggregation failed for %s", raw_path)
            failed_paths.append(raw_path)
    return saved_paths, failed_paths
