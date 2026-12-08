import json

from forever_ah_pipeline.api_client import get_access_token, api_get, CLIENT_ID, CLIENT_SECRET


token = get_access_token(CLIENT_ID, CLIENT_SECRET)

HERBS = {"Peacebloom": 2447, "Silverleaf": 765, "Earthroot": 2449}


def find_item(auctions: list[dict], item_id: int) -> list[dict]:
        return [a for a in auctions if a["item"]["id"] == item_id] 



if __name__ == "__main__":
    for house_id in [110, 111]:
        data = api_get(f"/data/wow/ruleset/2/auctions/{house_id}/commodities", token)
        commodities = data.get("auctions", [])

        for name, item_id in HERBS.items():
            matches = find_item(commodities, item_id)
            if not matches:
                print(house_id, name, "brak w commodities")
                continue

            min_price = min(a["unit_price"] for a in matches)
            total_quantity = sum(a["quantity"] for a in matches) 
            print(house_id, name, min_price, "miedzi,", total_quantity, "szt.")