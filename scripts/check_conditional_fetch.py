from forever_ah_pipeline.api_client import CLIENT_ID, CLIENT_SECRET, get_access_token
from forever_ah_pipeline.collect import fetch_all_snapshots

if __name__ == "__main__":
    token = get_access_token(CLIENT_ID, CLIENT_SECRET)

    first = fetch_all_snapshots(token=token, last_modified={})
    print(len(first))
    last_modified = {f"{s.house_id}/{s.endpoint}": s.last_modified_header for s in first}
    print(last_modified)

    second = fetch_all_snapshots(token=token, last_modified=last_modified)
    print(len(second))

