import gzip
import json
import time

from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, api_get, create_session, get_access_token

HOUSE_IDS = [111, 114]
ENDPOINTS = ["", "/commodities"]  # zwykłe aukcje i commodities
RUNS_PER_MONTH = 24 * 30


def size_mb(n_bytes: int) -> float:
    return n_bytes / 1024 / 1024


if __name__ == "__main__":
    token = get_access_token(create_session(), CLIENT_ID, CLIENT_SECRET)
    total_raw = 0
    total_gzip = 0

    for house_id in HOUSE_IDS:
        for endpoint in ENDPOINTS:
            start = time.perf_counter()
            data = api_get(f"/data/wow/ruleset/2/auctions/{house_id}{endpoint}", token)
            elapsed = time.perf_counter() - start

            raw_bytes = json.dumps(data).encode("utf-8")
            gzip_bytes = gzip.compress(raw_bytes)

            total_raw += len(raw_bytes)
            total_gzip += len(gzip_bytes)

            n_entries = len(data.get("auctions", []))
            print(
                f"{house_id}{endpoint or ' (auctions)'}: {n_entries} wpisów, "
                f"{size_mb(len(raw_bytes)):.1f} MB raw, "
                f"{size_mb(len(gzip_bytes)):.1f} MB gzip, {elapsed:.1f} s"
            )

    print(f"Jeden przebieg: {size_mb(total_raw):.1f} MB raw, {size_mb(total_gzip):.1f} MB gzip")
    print(f"Miesięcznie: {RUNS_PER_MONTH*size_mb(total_raw):.1f} MB raw, {RUNS_PER_MONTH*size_mb(total_gzip):.1f} MB gzip")  