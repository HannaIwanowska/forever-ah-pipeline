"""Load price aggregates of raw snapshots from the bucket into BigQuery.

Without arguments: snapshots from yesterday and today (UTC) that are missing from the table.
With --start-date and --end-date: recalculate all snapshots from these days (inclusive, UTC).
"""

import argparse
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from google.cloud import bigquery, storage

from forever_ah_pipeline.config import load_config
from forever_ah_pipeline.pipeline import run_aggregation

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "config" / "collection.yaml"
# Partitions of the table expire after 28 days (infra/setup_bigquery.sh),
# so rows loaded for an older day would disappear right away.
MAX_AGE_DAYS = 27

logger = logging.getLogger(__name__)


def parse_dates(today: date) -> tuple[date, date, bool]:
    """(start_date, end_date, recalculate) from the command line; invalid dates end the script with code 2."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--start-date", type=date.fromisoformat, help="first day to recalculate, YYYY-MM-DD")
    parser.add_argument("--end-date", type=date.fromisoformat, help="last day to recalculate, YYYY-MM-DD")
    args = parser.parse_args()

    if args.start_date is None and args.end_date is None:
        return today - timedelta(days=1), today, False
    if args.start_date is None or args.end_date is None:
        parser.error("--start-date and --end-date must be given together")
    if args.start_date > args.end_date:
        parser.error("--start-date is later than --end-date")
    if args.end_date > today:
        parser.error(f"--end-date is in the future (today is {today} UTC)")
    oldest = today - timedelta(days=MAX_AGE_DAYS)
    if args.start_date < oldest:
        parser.error(f"--start-date is too old: table partitions expire after 28 days, the oldest day is {oldest}")
    return args.start_date, args.end_date, True


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    start_date, end_date, recalculate = parse_dates(today=datetime.now(timezone.utc).date())
    logger.info("Aggregating snapshots from %s to %s, recalculate=%s", start_date, end_date, recalculate)

    config = load_config(CONFIG_PATH)
    bucket = storage.Client().bucket(config.bucket_name)
    client = bigquery.Client(location=config.bigquery_location)

    result = run_aggregation(
        config=config,
        bucket=bucket,
        client=client,
        start_date=start_date,
        end_date=end_date,
        recalculate=recalculate,
    )
    logger.info(
        "Snapshots loaded: %d, newly rejected: %d, failed: %d",
        len(result.loaded_paths),
        len(result.rejected_paths),
        len(result.failed),
    )
    if result.rejected_paths:
        logger.error("Rejected, will be omitted from now on: %s", ", ".join(result.rejected_paths))
    if result.failed:
        logger.error("Aggregation failed for: %s", ", ".join(result.failed))
    if result.rejected_paths or result.failed:
        sys.exit(1)
