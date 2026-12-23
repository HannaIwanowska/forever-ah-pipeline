from pathlib import Path
import gzip
import json

from forever_ah_pipeline.storage import parse_snapshot_path, aggregates_path, load_snapshot
from forever_ah_pipeline.aggregate import offers_to_frame, aggregate_offers

RAW_DIR = Path("data/raw")
OUT_DIR = Path("data")


for raw_path in sorted(RAW_DIR.glob("**/*.json.gz")):
    info = parse_snapshot_path(raw_path.relative_to("data"))
    snapshot = load_snapshot(raw_path)
    offers = offers_to_frame(snapshot, info.endpoint)
    agg = aggregate_offers(offers, info.snapshot_ts, info.house_id, info.endpoint)
    out_path = OUT_DIR / aggregates_path(info)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    agg.to_parquet(out_path, index=False)
    print("Saved", out_path, len(agg), "rows")