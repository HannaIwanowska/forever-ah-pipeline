from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, api_get, create_session, get_access_token

PROJECT_ROOT = Path(__file__).resolve().parents[1]
OUTPUT_PATH = PROJECT_ROOT / "data" / "reference" / "herbs.csv"


if __name__ == "__main__":
    token = get_access_token(create_session(), CLIENT_ID, CLIENT_SECRET)
    search_response = api_get(
        "/data/wow/search/item", 
        token, 
        namespace="static-forever-eu", 
        params={"orderby": "id", "item_class.id": 7, "item_subclass.id": 9}
    ) 

    rows = [
        {
            "item_id": r["data"]["id"],
            "name_en": r["data"]["name"]["en_GB"], 
            "item_class_id": r["data"]["item_class"]["id"],
            "item_subclass_id": r["data"]["item_subclass"]["id"],
            "sell_price": r["data"]["sell_price"],
        }
        for r in search_response["results"]
    ]

    df = pd.DataFrame(rows)
    df["fetched_at"] = datetime.now(timezone.utc)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUTPUT_PATH, index=False)
    print(f"Zapisano {len(df)} ziół do {OUTPUT_PATH}")