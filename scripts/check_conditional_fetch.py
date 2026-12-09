from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, get_access_token
from forever_ah_pipeline.collect import fetch_snapshot

PATH = "/data/wow/ruleset/2/auctions/114/commodities"

if __name__ == "__main__":
    token = get_access_token(CLIENT_ID, CLIENT_SECRET)

    first = fetch_snapshot(PATH, token)
    if first is None:
        raise RuntimeError("First fetch without If-Modified-Since should return data")
    print("1. pobranie:", first.last_modified, "| nagłówek:", first.last_modified_header,
          "| wpisów:", len(first.data.get("auctions", [])))

    second = fetch_snapshot(PATH, token, if_modified_since=first.last_modified_header) 
    print("2. pobranie:", "brak zmian (304)" if second is None else "nowe dane")