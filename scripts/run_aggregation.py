import logging
import sys
from pathlib import Path

from forever_ah_pipeline.pipeline import run_aggregation

RAW_DIR = Path("data/raw")
OUT_DIR = Path("data")

logger = logging.getLogger(__name__)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    saved_paths, failed_paths = run_aggregation(raw_dir=RAW_DIR, out_dir=OUT_DIR)
    for path in saved_paths:
        logger.info("Aggregates saved into: %s", path)
    if failed_paths:
        logger.error("Aggregation failed for: %s", ", ".join(str(path) for path in failed_paths))
        sys.exit(1)
